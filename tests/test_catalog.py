import json
import hashlib
import http.client
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from catalog import Catalog, parse_models, parse_releases, parse_package, site_url

FIXTURES=Path(__file__).parent/'fixtures'/'xiaomirom'


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html={name:(FIXTURES/(name+'.html')).read_text(encoding='utf-8') for name in ('series','rom','download')}
        cls.models=parse_models(cls.html['series'])
        cls.model=next(m for m in cls.models if m['codename']=='prague')
        cls.releases=parse_releases(cls.html['rom'],cls.model)

    def test_phone_china_scope(self):
        self.assertGreater(len(self.models),100)
        self.assertTrue(all(m['region']=='china' and '-china-' in m['url'] for m in self.models))
        self.assertTrue(all('pad' not in m['name'].lower() for m in self.models))
        self.assertEqual(len({m['codename'] for m in self.models}),len(self.models))

    def test_both_types_and_all_mirrors(self):
        self.assertEqual(len(self.releases),20)
        for kind in ('recovery','fastboot'):
            release=next(r for r in self.releases if r['kind']==kind)
            package=parse_package(self.html['download'],release)
            self.assertEqual(len(package['mirrors']),5)
            self.assertTrue(all(u.endswith(package['filename']) for u in package['mirrors']))
            self.assertIsNone(package['md5'])

    def test_unpaired_versions_not_dropped(self):
        recovery={r['version'] for r in self.releases if r['kind']=='recovery'}
        fastboot={r['version'] for r in self.releases if r['kind']=='fastboot'}
        self.assertEqual(recovery-fastboot, {'OS4.0.0.13.XAACNXM', 'OS4.0.0.3.XAACNXM'})
        self.assertEqual(len(self.releases),len(recovery)+len(fastboot))

    def test_mismatch_and_scope_errors(self):
        release=self.releases[0].copy(); release['codename']='wrong'
        with self.assertRaises(ValueError): parse_package(self.html['download'],release)
        with self.assertRaises(ValueError): site_url('https://example.com/rom/test')
        with self.assertRaises(ValueError): parse_models('<html>No models</html>')
        with tempfile.TemporaryDirectory() as directory:
            catalog=Catalog(directory)
            with patch.object(catalog,'models',return_value=self.models), self.assertRaises(ValueError):
                catalog.releases({'codename':'wrong','url':self.model['url']})

    def test_truncated_page_falls_back_to_saved_catalog(self):
        url=self.model['url']
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/(hashlib.sha256(url.encode()).hexdigest()+'.json')
            path.write_text(json.dumps({'url':url,'fetched_at':0,'html':self.html['rom']}),encoding='utf-8')
            events=[]
            catalog=Catalog(directory,notify=lambda e,**k:events.append(k))
            with patch('catalog.urllib.request.urlopen',side_effect=http.client.IncompleteRead(b'partial')):
                self.assertEqual(catalog.fetch(url,refresh=True),self.html['rom'])
            self.assertTrue(any('过期缓存' in k.get('message','') for k in events))


if __name__=='__main__': unittest.main()
