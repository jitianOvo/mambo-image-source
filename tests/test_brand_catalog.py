import copy
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from brand_catalog import (BrandCatalog, FirmwareCatalog, VIOLET_BASE, OPUS_BASE,
                           LENOVO_URL, download_headers, download_url, public_script_json)
from cache_store import CATALOG_TTL


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.catalog = BrandCatalog(Path(self.temp.name))
        self.calls = []
        self.link_count = 0
        self.raw_names = ['[C16动态解析]OnePlus 16', '[普通]一加16（PYB110）']
        self.lenovo_version = 'TB323_ZUXOS_2.5.10.055'
        self.catalog.request = self.request

    def tearDown(self):
        self.temp.cleanup()

    def request(self, url, payload=None, script=False):
        self.calls.append((url, copy.deepcopy(payload)))
        path = urlsplit(url).path
        if path.endswith('/series'):
            return {'items': ['数字系列']}
        if path.endswith('/devices'):
            return {'items': self.raw_names}
        if path.endswith('/versions'):
            return {'items': [{'name': 'PYB110_17.0.2.301(CN01)'}, {'name': 'PYB110_17.0.2.99(CN01)'}]}
        if path.endswith('/download-link'):
            self.link_count += 1
            return {'links': [f'https://cdn.example/固件.zip?Signature=a%2Fb%3D&n={self.link_count}'],
                    'requestHeaders': {'user-agent': 'ROM Client', 'referer': 'https://www.flyme.com/firmware.html#3'}}
        if url == LENOVO_URL:
            return {'code': 200, 'data': [{'mtm': 'OTHER,ZAH20097CN', 'latest_version': self.lenovo_version,
                                         'server_version_name': self.lenovo_version+'_Tool.7z',
                                         'download_url': 'https://cdn.example/工具包.7z'}]}
        rows = [{'brand': 'iQOO', 'deviceName': 'iQOO 15', 'region': '国行', 'series': '数字系列',
                 'versions': [{'version': 'PD2505_A_16.0.12', 'androidVersion': '16', 'releaseDate': '2026-10-01', 'needsResolve': True}]},
                {'brand': 'iQOO', 'deviceName': 'iQOO 15', 'region': '国行', 'series': '数字系列',
                 'versions': [{'version': 'PD2505_A_16.0.12'}, {'version': 'PD2505_A_16.0.9'}]},
                {'brand': 'iQOO', 'deviceName': 'iQOO Global', 'region': '海外', 'series': '数字系列'}]
        if path.endswith('summary.js'):
            return 'window.ROMS_SUMMARY = '+json.dumps({'devices': rows})+';'
        if path.endswith('roms_iqoo.js'):
            return '// public data\nwindow.ROMS_DB = (window.ROMS_DB || []).concat('+json.dumps(rows)+');'
        raise AssertionError('Unexpected endpoint: '+url)

    def test_violet_merges_aliases_and_caches_directory(self):
        models = self.catalog.models('一加')
        self.assertEqual(len(models), 1)
        self.assertEqual(models[0]['name'], '一加 16')
        self.assertEqual(len(models[0]['aliases']), 2)
        before = len(self.calls)
        self.assertEqual(self.catalog.models('一加'), models)
        self.assertEqual(len(self.calls), before)
        self.assertTrue(self.catalog.last_status['cached'])
        self.catalog.models('一加', refresh=True)
        self.assertGreater(len(self.calls), before)

    def test_violet_versions_keep_exact_device_queries_and_natural_order(self):
        model = self.catalog.models('一加')[0]
        releases = self.catalog.releases(model)
        self.assertEqual(len(releases),2)
        calls = [parse_qs(urlsplit(u).query) for u, _ in self.calls if '/versions?' in u]
        self.assertEqual([x['device'][0] for x in calls], self.raw_names)
        self.assertIn('.301', releases[0]['version'])
        self.assertIn('.99', releases[-1]['version'])
        count = len(self.calls)
        self.assertEqual(self.catalog.releases(model), releases)
        self.assertEqual(len(self.calls), count)

    def test_resolve_links_fresh_each_click_and_ignore_tampered_selection(self):
        model = self.catalog.models('一加')[0]
        release = self.catalog.releases(model)[0]
        tampered = copy.deepcopy(release)
        tampered['query']['Device'] = 'wrong model'
        a = self.catalog.package(tampered)
        b = self.catalog.package(release)
        self.assertNotEqual(a['mirrors'], b['mirrors'])
        self.assertEqual(self.calls[-1][1], release['query'])
        self.assertEqual(a['request_headers']['Referer'], 'https://www.flyme.com/firmware.html')
        self.assertIn('Signature=a%2Fb%3D', a['mirrors'][0])
        self.assertIsNone(self.catalog.peek('package', release))
        self.assertNotIn('Signature=', ''.join(p.read_text(encoding='utf-8') for p in Path(self.temp.name).glob('*.json')))
        with self.assertRaises(ValueError):
            self.catalog.package({**release, 'release_id': 'not-in-catalog'})

    def test_corrupt_cache_is_ignored(self):
        model = self.catalog.models('一加')[0]
        broken = copy.deepcopy(model)
        del broken['aliases']
        self.catalog.cache.put('brand-models', '一加', [broken])
        self.assertIsNone(self.catalog.peek('models', '一加'))
        model = self.catalog.models('一加')[0]
        release = self.catalog.releases(model)[0]
        release['query']['Device'] = 'unrelated'
        self.catalog.cache.put('brand-releases', self.catalog._cache_key('releases', model), [release])
        self.assertIsNone(self.catalog.peek('releases', model))

    def test_expired_cache_offline_does_not_get_new_timestamp(self):
        models = self.catalog.models('一加')
        stamp = time.time()-CATALOG_TTL-1
        self.catalog.cache.put('brand-models', '一加', models, fetched_at=stamp)
        with patch.object(self.catalog, 'request', side_effect=OSError('offline')):
            self.assertEqual(self.catalog.models('一加'), models)
        self.assertTrue(self.catalog.last_status['stale'])
        self.assertEqual(self.catalog.peek('models','一加')['fetched_at'], stamp)

    def test_opus_public_catalog_only_and_china_filter(self):
        models = self.catalog.models('iQOO')
        self.assertEqual(len(models), 1)
        releases = self.catalog.releases(models[0])
        self.assertEqual(len(releases), 2)
        self.assertTrue(all(r['website_only'] for r in releases))
        with self.assertRaisesRegex(ValueError, '网站获取链接'):
            self.catalog.package(releases[0])
        self.assertTrue(all('/api/' not in url for url,_ in self.calls))

    def test_opus_derived_cache_keeps_snapshot_age(self):
        model = self.catalog.models('iQOO')[0]
        script = self.request(OPUS_BASE+'/data/roms_iqoo.js')
        stamp = time.time()-3600
        self.catalog.cache.put('public-brand','opus-data-iQOO',public_script_json(script),fetched_at=stamp)
        self.catalog.releases(model)
        self.assertEqual(self.catalog.peek('releases',model)['fetched_at'],stamp)

    def test_opus_dates_win_over_device_code_order(self):
        model=self.catalog.models('iQOO')[0]
        rows=[{'brand':'iQOO','deviceName':model['name'],'region':'国行','versions':[
            {'version':'PD2218_MA_13.2','releaseDate':'2023-02-11'},
            {'version':'PD2217_MA_16.5','releaseDate':'2026-11-18'}]}]
        self.catalog.cache.put('public-brand','opus-data-iQOO',rows)
        releases=self.catalog.releases(model)
        self.assertEqual(releases[0]['version'],'PD2217_MA_16.5')

    def test_lenovo_presets_exact_mtm_and_changed_version(self):
        models = self.catalog.models('联想')
        self.assertEqual(len(models),4)
        self.assertEqual(self.calls,[])
        with self.assertRaisesRegex(ValueError,'对应 MTM'):
            self.catalog.releases(models[0])
        release = self.catalog.releases(models[-1])[0]
        self.assertEqual(release['kind'],'fastboot')
        self.assertTrue(self.catalog.package(release)['filename'].endswith('.7z'))
        self.lenovo_version = 'TB323_NEW'
        with self.assertRaisesRegex(ValueError,'已被替换'):
            self.catalog.package(release)

    def test_envelope_parser_rejects_executable_suffix(self):
        for text in ('window.ROMS_SUMMARY = {}; alert(1)', 'evil()', 'window.ROMS_SUMMARY = [];'):
            with self.assertRaises(ValueError):
                public_script_json(text,summary=True)

    def test_safe_headers_and_signed_query_unchanged(self):
        for headers in ({'Cookie':'session'}, {'Authorization':'secret'}, {'Referer':'file:///test'}, {'User-Agent':'x\r\nInjected: y'}):
            with self.assertRaises(ValueError):
                download_headers(headers)
        url='https://cdn.example/知识库/包.zip?Signature=%2FAb%2B%3D&t=123'
        normalized=download_url(url)
        self.assertEqual(urlsplit(url).query,urlsplit(normalized).query)
        self.assertNotIn('知识库',normalized)

    def test_facade_dispatch_does_not_change_xiaomi_identity(self):
        facade=FirmwareCatalog(Path(self.temp.name)/'mi')
        facade.brands=self.catalog
        self.assertEqual(facade.models(brand='联想'),self.catalog.models('联想'))
        self.assertEqual(facade.peek('models',{'brand':'联想'})['data'],self.catalog.models('联想'))


if __name__ == '__main__':
    unittest.main()
