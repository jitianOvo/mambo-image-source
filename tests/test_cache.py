import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import catalog as module
from cache_store import TimedCache, CATALOG_TTL, PROBE_TTL
from catalog import Catalog, SERIES, parse_models, parse_releases
from downloader import SourceScheduler
from source_health import SourceHealth, atomic_json
from test_catalog import FIXTURES
from test_sources_v04 import result


class TimedCacheTests(unittest.TestCase):
    def test_expiry_memory_isolation_and_cross_instance_updates(self):
        with tempfile.TemporaryDirectory() as directory:
            now = [1000]
            cache = TimedCache(directory, clock=lambda: now[0])
            cache.put('models', 'a', [{'name': 'old'}])
            cache.get('models', 'a', 10)['data'][0]['name'] = 'changed'
            self.assertEqual(cache.get('models', 'a', 10)['data'][0]['name'], 'old')
            TimedCache(directory, clock=lambda: now[0]).put('models', 'a', [{'name': 'new'}])
            self.assertEqual(cache.get('models', 'a', 10)['data'][0]['name'], 'new')
            now[0] += 10
            self.assertIsNone(cache.get('models', 'a', 10))
            self.assertFalse(cache.get('models', 'a', 10, stale=True)['fresh'])

    def test_corruption_and_size_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = TimedCache(directory)
            for data in ('null', '[]', '{broken', '{"fetched_at":null}', 'x'*(8*1024*1024+1)):
                cache.path('models', 'a').write_text(data, encoding='utf-8')
                self.assertIsNone(cache.get('models', 'a', 100))

    def test_retention_only_removes_own_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / 'boot.img'
            original.write_bytes(b'keep')
            cache = TimedCache(root/'derived', max_entries=3)
            for i in range(8):
                cache.put('models', str(i), [i])
            self.assertEqual(len(list((root/'derived').glob('*.json'))), 3)
            self.assertEqual(original.read_bytes(), b'keep')


class CatalogCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.catalog = Catalog(self.temp.name)
        self.html = {name:(FIXTURES/(name+'.html')).read_text(encoding='utf-8')
                     for name in ('series', 'rom', 'download')}
        self.model = next(m for m in parse_models(self.html['series']) if m['codename']=='prague')
        self.releases = parse_releases(self.html['rom'], self.model)
        self.release = self.releases[0]
        self.pages = {SERIES:self.html['series'], self.model['url']:self.html['rom'],
                      self.release['detail_url']:self.html['download']}
        self.stamp = time.time()-100
        for url, html in self.pages.items():
            atomic_json(self.catalog.page_path(url), dict(url=url, html=html, fetched_at=self.stamp))

    def tearDown(self):
        self.temp.cleanup()

    def response(self, req, **kwargs):
        response = MagicMock()
        response.__enter__.return_value = response
        response.url = req.full_url
        response.read.return_value = self.pages[req.full_url].encode()
        return response

    def test_repeat_and_restart_avoid_network_and_html_parsing(self):
        with patch('catalog.urllib.request.urlopen') as network:
            expected = self.catalog.package(self.release)
            with patch('catalog.parse_models', side_effect=AssertionError('reparsed models')), \
                 patch('catalog.parse_releases', side_effect=AssertionError('reparsed versions')), \
                 patch('catalog.parse_package', side_effect=AssertionError('reparsed package')):
                for _ in range(5):
                    self.assertEqual(self.catalog.package(self.release), expected)
                    self.assertEqual(Catalog(self.temp.name).package(self.release), expected)
            network.assert_not_called()

    def test_environment_is_read_at_construction(self):
        with patch.dict('os.environ', {'MAMBO_CATALOG_CACHE':self.temp.name}):
            self.assertEqual(Catalog().cache, Path(self.temp.name))

    def test_manual_refresh_requests_selected_page_once(self):
        self.catalog.package(self.release)
        with patch('catalog.urllib.request.urlopen', side_effect=self.response) as network:
            self.catalog.releases(self.model, refresh=True)
        self.assertEqual([c.args[0].full_url for c in network.call_args_list], [self.model['url']])
        self.assertFalse(self.catalog.last_status['cached'])

    def test_expired_versions_refresh_once(self):
        self.catalog.releases(self.model)
        path = self.catalog.page_path(self.model['url'])
        page = json.loads(path.read_text(encoding='utf-8'))
        page['fetched_at'] = time.time()-CATALOG_TTL-1
        atomic_json(path, page)
        with patch('catalog.urllib.request.urlopen', side_effect=self.response) as network:
            self.assertEqual(self.catalog.releases(self.model), self.releases)
        self.assertEqual(network.call_count, 1)
        self.assertTrue(self.catalog.peek('releases', self.model)['fresh'])

    def test_offline_fallback_keeps_original_age(self):
        path = self.catalog.page_path(self.model['url'])
        page = json.loads(path.read_text(encoding='utf-8'))
        stamp = time.time()-CATALOG_TTL-1
        page['fetched_at'] = stamp
        atomic_json(path, page)
        with patch('catalog.urllib.request.urlopen', side_effect=OSError('offline')):
            self.assertEqual(self.catalog.releases(self.model), self.releases)
        saved = self.catalog.peek('releases', self.model)
        self.assertFalse(saved['fresh'])
        self.assertEqual(saved['fetched_at'], stamp)
        self.assertTrue(self.catalog.last_status['stale'])

    def test_source_page_change_invalidates_parsed_cache(self):
        self.catalog.package(self.release)
        path = self.catalog.page_path(self.release['detail_url'])
        page = json.loads(path.read_text(encoding='utf-8'))
        page['html'] += '\n<!-- updated -->'
        atomic_json(path, page)
        self.assertIsNone(self.catalog.peek('package', self.release))
        with patch('catalog.parse_package', wraps=module.parse_package) as parse:
            self.catalog.package(self.release)
        self.assertEqual(parse.call_count, 1)

    def test_corrupt_parsed_data_rebuilds_from_html(self):
        self.catalog.releases(self.model)
        key, _ = self.catalog._identity('releases', self.model)
        self.catalog.parsed.put('releases', key, [{'region':'china'}])
        with patch('catalog.urllib.request.urlopen') as network:
            self.assertEqual(self.catalog.releases(self.model), self.releases)
        network.assert_not_called()

    def test_cached_package_cannot_bypass_catalog_scope(self):
        self.catalog.package(self.release)
        wrong = {**self.release, 'region':'global'}
        with self.assertRaises(ValueError):
            self.catalog.package(wrong)
        self.assertIsNone(self.catalog.peek('package', wrong))
        with patch.object(self.catalog, 'models', return_value=[]), self.assertRaises(ValueError):
            self.catalog.package(self.release)

    def test_read_only_peek_never_fetches_missing_data(self):
        with patch('catalog.urllib.request.urlopen') as network, patch('catalog.parse_releases') as parse:
            self.assertIsNone(self.catalog.peek('releases', self.model))
        network.assert_not_called()
        parse.assert_not_called()


class ProbeCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.now = 1000000
        self.health = SourceHealth(Path(self.temp.name)/'health.json', clock=lambda:self.now)
        self.url = 'https://source.test/rom.zip'

    def tearDown(self):
        self.temp.cleanup()

    def scheduler(self, urls=None, **kwargs):
        return SourceScheduler(urls or [self.url], health=self.health, **kwargs)

    def test_repeat_reuses_probe_without_sliding_expiration(self):
        with patch('downloader.probe', side_effect=result) as probe:
            self.scheduler().next_source()
            self.now += 120
            self.scheduler().next_source()
            self.assertEqual(probe.call_count, 1)
            self.now += PROBE_TTL-120
            self.scheduler().next_source()
            self.assertEqual(probe.call_count, 2)

    def test_explicit_recheck_ignores_success_cache(self):
        with patch('downloader.probe', side_effect=result) as probe:
            self.scheduler().next_source()
            self.scheduler().recheck()
            self.assertEqual(probe.call_count, 2)

    def test_failure_discards_success_and_cooldown_wins(self):
        scheduler = self.scheduler()
        with patch('downloader.probe', side_effect=result):
            scheduler.next_source()
        scheduler.fail(self.url, OSError('offline'))
        self.assertFalse(scheduler.probes.store.path('probe', self.url).exists())
        with patch('downloader.probe') as probe, self.assertRaises(OSError):
            self.scheduler().next_source()
        probe.assert_not_called()

    def test_exact_url_keys_do_not_share_tokens_or_files(self):
        urls = [self.url+'?token=a', self.url+'?token=b', self.url.replace('rom.zip','other.zip')]
        with patch('downloader.probe', side_effect=result) as probe:
            for url in urls:
                self.scheduler([url]).next_source()
            self.assertEqual(probe.call_count, 3)

    def test_corrupt_cached_probe_is_checked_again(self):
        scheduler = self.scheduler()
        scheduler.probes.store.put('probe', self.url, {'url':self.url})
        with patch('downloader.probe', side_effect=result) as probe:
            self.scheduler().next_source()
        self.assertEqual(probe.call_count, 1)

    def test_cached_source_still_requires_range_and_matching_content(self):
        scheduler = self.scheduler()
        with patch('downloader.probe', side_effect=result):
            scheduler.next_source()
        with patch('downloader.probe') as probe, self.assertRaises(OSError):
            self.scheduler().next_source(result('https://other.test/rom.zip', fingerprint='different'))
        probe.assert_not_called()
        self.assertIsNone(scheduler.probes.get(self.url))


if __name__ == '__main__':
    unittest.main()
