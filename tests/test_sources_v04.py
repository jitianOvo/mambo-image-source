import http.client
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from source_health import SourceHealth, PREFERRED_HOSTS
from downloader import SourceScheduler
from xiaomi_worker import run


def result(url, speed=100, fingerprint='same'):
    return dict(url=url, size=1000000, head_sha256=fingerprint, tail_sha256='tail',
                range=True, speed=speed, probe_bytes=196608, seconds=1, etag=None)


class SourceHealthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)/'health.json'
        self.now = 1000000
        self.health = SourceHealth(self.path, clock=lambda:self.now)

    def tearDown(self):
        self.temp.cleanup()

    def forbidden(self):
        return urllib.error.HTTPError('https://host.test/a.zip', 403, 'Forbidden', {}, None)

    def test_single_file_failure_does_not_ban_host(self):
        self.health.failure('https://host.test/a.zip', self.forbidden())
        self.assertFalse(self.health.available('https://host.test/a.zip'))
        self.assertTrue(self.health.available('https://host.test/b.zip'))
        loaded = SourceHealth(self.path, clock=lambda:self.now)
        self.assertFalse(loaded.available('https://host.test/a.zip'))
        self.now += 1801
        self.assertTrue(loaded.available('https://host.test/a.zip'))

    def test_host_cooldown_requires_three_distinct_files_and_expires(self):
        for _ in range(4):
            self.health.failure('https://host.test/a.zip', self.forbidden())
        self.assertTrue(self.health.available('https://host.test/b.zip'))
        for name in ('b', 'c'):
            self.health.failure(f'https://host.test/{name}.zip', self.forbidden())
        self.assertFalse(self.health.available('https://host.test/new.zip'))
        self.now += 86401
        self.assertTrue(self.health.available('https://host.test/new.zip'))

    def test_missing_files_do_not_ban_host(self):
        for name in ('a', 'b', 'c'):
            self.health.failure(f'https://host.test/{name}.zip',
                                urllib.error.HTTPError('',404,'Not Found',{},None))
        self.assertTrue(self.health.available('https://host.test/d.zip'))

    def test_primary_preference_checks_only_one_source(self):
        urls = ['https://'+host+'/a.zip' for host in reversed(PREFERRED_HOSTS)]
        with patch('downloader.probe', side_effect=result) as probe:
            selected = SourceScheduler(urls, health=self.health).next_source()
        self.assertEqual(selected['url'], 'https://'+PREFERRED_HOSTS[0]+'/a.zip')
        self.assertEqual(probe.call_count, 1)

    def test_skips_cooldown_without_request_and_rechecks_on_demand(self):
        bad, good = 'https://host.test/a.zip', 'https://backup.test/a.zip'
        self.health.failure(bad, self.forbidden())
        with patch('downloader.probe', side_effect=result) as probe:
            self.assertEqual(SourceScheduler([bad,good], health=self.health).next_source()['url'], good)
            self.assertEqual([c.args[0] for c in probe.call_args_list], [good])
        with patch('downloader.probe', side_effect=result) as probe:
            SourceScheduler([bad,good], health=self.health).recheck()
            self.assertEqual(probe.call_count,2)
        self.assertTrue(self.health.available(bad))

    def test_all_cooling_stops_without_silent_retries(self):
        url='https://host.test/a.zip'; self.health.failure(url,self.forbidden())
        with patch('downloader.probe') as probe, self.assertRaises(OSError):
            SourceScheduler([url],health=self.health).next_source()
        probe.assert_not_called()

    def test_lazy_failover_rejects_mismatched_content(self):
        urls=['https://host.test/a.zip','https://other.test/a.zip','https://third.test/a.zip']
        def check(url):
            return result(url, fingerprint='different' if 'other.test' in url else 'same')
        with patch('downloader.probe',side_effect=check) as probe:
            scheduler=SourceScheduler(urls, health=self.health)
            primary=scheduler.next_source()
            backup=scheduler.next_source(primary)
        self.assertEqual(backup['url'],urls[2])
        self.assertEqual(probe.call_count,3)
        self.assertFalse(self.health.available(urls[1]))

    def test_full_download_entry_removed(self):
        with patch('xiaomi_worker.Catalog') as catalog, self.assertRaises(ValueError):
            run('download',{})
        catalog.assert_not_called()

    def test_bad_health_record_is_ignored(self):
        self.path.write_text('{"version":1,"hosts":null}',encoding='utf-8')
        health=SourceHealth(self.path)
        self.assertTrue(health.available('https://host.test/a.zip'))

    def test_numeric_strings_in_cache_are_normalized(self):
        self.path.write_text(json.dumps({'version':1,'urls':{'https://host.test/a.zip':{'until':str(self.now+60)}},'hosts':{}}),encoding='utf-8')
        self.assertFalse(SourceHealth(self.path,clock=lambda:self.now).available('https://host.test/a.zip'))

    def test_partial_reads_count_towards_partition_budget(self):
        from downloader import pooled_remote_class
        from test_extractor import FakeResponse
        sources=[result('https://host.test/a.zip'),result('https://backup.test/a.zip')]
        with patch('extractor.Remote.__init__'):
            remote=pooled_remote_class()(sources,20,lambda *a,**k:None)
        remote.total=0;remote.budget=20;remote.notify=lambda *a,**k:None
        response=FakeResponse(b'12345678',206,{'Content-Range':'bytes 0-15/1000000'})
        with patch('downloader.request',return_value=response) as request:
            with self.assertRaisesRegex(ValueError,'流量预算'):
                remote.fetch(0,16)
        self.assertEqual(remote.total,8)
        self.assertEqual(request.call_count,1)


if __name__=='__main__':unittest.main()
