import copy
import io
import json
import tempfile
import tkinter as tk
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch
from app import App
from app_info import VERSION,REPOSITORY_URL
from brand_catalog import BrandCatalog,public_script_json
from release_notes import bundled_notes,plain_notes
from updates import Preferences
import updates
import test_updates_v10


class PublicReleaseTests(unittest.TestCase):
    setUp=test_updates_v10.UpdateTests.setUp
    tearDown=test_updates_v10.UpdateTests.tearDown
    signed=test_updates_v10.UpdateTests.signed
    def fallback(self,api_code=403,public_code=None,remaining='0'):
        def fetch(url,limit):
            if 'api.github.com' in url:
                raise urllib.error.HTTPError(url,api_code,'blocked',{'X-RateLimit-Remaining':remaining},io.BytesIO())
            if public_code:raise urllib.error.HTTPError(url,public_code,'missing',{},io.BytesIO())
            if url.endswith('.atom'):
                return ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><link href="'+REPOSITORY_URL+
                    '/releases/tag/v1.1.0"/><content type="html">&lt;p&gt;新的功能&lt;/p&gt;</content></entry></feed>').encode()
            return self.sig if url.endswith('.sig') else self.raw
        return fetch

    def test_rate_limit_falls_back_to_signed_public_assets_and_notes(self):
        result=updates.check_release(fetch=self.fallback())
        self.assertEqual(result['status'],'available');self.assertEqual(result['notes'],'新的功能')
        self.assertEqual(updates.check_release(fetch=self.fallback(),skip='1.1.0')['status'],'skipped')

    def test_public_missing_is_not_reported_as_rate_limit(self):
        result=updates.check_release(fetch=self.fallback(public_code=404))
        self.assertEqual(result['status'],'unpublished');self.assertIn('Release',result['message'])

    def test_arbitrary_403_is_not_rate_limited(self):
        self.assertEqual(updates.check_release(fetch=self.fallback(public_code=403,remaining='20'))['status'],'unavailable')
        self.assertEqual(updates.check_release(fetch=self.fallback(public_code=403))['status'],'rate_limited')

    def test_fallback_signature_failure_is_not_accepted(self):
        self.sig=b'invalid'
        with self.assertRaisesRegex(ValueError,'签名'):updates.check_release(fetch=self.fallback())


class RedmagicCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.catalog=BrandCatalog(self.temp.name)
        self.rows=json.loads((Path(__file__).parent/'fixtures/redmagic_regions.json').read_text(encoding='utf-8'))
        self.calls=[]
        def request(url,**kwargs):
            self.calls.append(url)
            self.assertTrue(url.endswith('/data/roms_redmagic.js'))
            return 'window.ROMS_DB = (window.ROMS_DB || []).concat('+json.dumps(self.rows)+');'
        self.catalog.request=request
    def tearDown(self):self.temp.cleanup()

    def test_live_shaped_fixture_preserves_all_versions_and_caches_once(self):
        models=self.catalog.models('红魔');self.assertEqual(len(models),2)
        self.assertEqual({m['name'] for m in models},{'红魔 9S Pro','红魔 11 Pro'})
        for model in models:
            versions=self.catalog.releases(model)
            expected={v['version'] for row in self.rows if row['deviceName'].replace('REDMAGIC','红魔')==model['name'] for v in row['versions']}
            self.assertEqual({r['version'] for r in versions},expected)
            self.assertTrue(versions[0]['website_only'])
        self.assertEqual(len(self.calls),1)
        self.catalog.models('红魔',refresh=True);self.assertEqual(len(self.calls),2)

    def test_unknown_and_overseas_regions_are_not_hidden(self):
        names=['V1','V1 · Europe','V1 · North America, Asia, and Other Regions','V1 · China / Europe']
        self.rows[0]['versions']=[{'version':v} for v in names]
        model=next(m for m in self.catalog.models('红魔') if m['name']=='红魔 9S Pro')
        self.assertEqual({r['version'] for r in self.catalog.releases(model)},set(names))

    def test_old_filtered_caches_are_rejected(self):
        models=self.catalog.models('红魔');model=models[0]
        versions=self.catalog.releases(model);versions[0].pop('catalog_policy')
        self.catalog.cache.put('brand-releases',self.catalog._cache_key('releases',model),versions)
        self.assertIsNone(self.catalog.peek('releases',model))
        model.pop('catalog_policy')
        self.catalog.cache.put('brand-models',self.catalog._cache_key('models','红魔'),[model])
        self.assertIsNone(self.catalog.peek('models','红魔'))


class AnnouncementTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=tk.Tk();self.root.withdraw();self.app=App(self.root)
        self.s=self.app.services;self.s.preferences=Preferences(Path(self.temp.name)/'preferences.json')
    def tearDown(self):
        self.app.process=None;self.app.on_close();self.temp.cleanup()

    def test_once_per_version_even_if_legacy_welcome_hidden(self):
        self.s.preferences.set(welcome_hidden=True,acknowledged_version='1.0.1')
        self.s.show_version_notes();self.assertIsNotNone(self.s.welcome)
        self.assertEqual(self.s.announcement_text.get('1.0','end').strip(),plain_notes(bundled_notes()).strip())
        self.s.ack_button.invoke();self.assertEqual(self.s.preferences.get('acknowledged_version'),VERSION)
        self.s.preferences=Preferences(self.s.preferences.path)
        self.s.show_version_notes();self.assertIsNone(self.s.welcome)
        self.s.show_version_notes(True);self.assertIsNotNone(self.s.welcome)

    def test_installed_notes_and_bundled_manual_upgrade_fallback(self):
        self.s.preferences.set(installed_release_notes={'version':VERSION,'notes':'来自 Release 的更新日志'})
        self.s.show_version_notes();self.assertIn('来自 Release',self.s.announcement_text.get('1.0','end'))
        self.s.preferences.set(installed_release_notes={'version':'9.0.0','notes':'其他版本'})
        self.assertNotIn('其他版本',self.s.current_notes());self.assertEqual(self.s.current_notes(),bundled_notes())

    def test_downloaded_notes_persist_for_new_process(self):
        self.s.available={'version':'1.1.0','notes':'更新后的日志'};self.s.show_update()
        self.root.after_cancel(self.s.timer)
        self.s.events.put(('downloaded',Path(self.temp.name)/'job-test'));self.s.poll()
        saved=Preferences(self.s.preferences.path).get('installed_release_notes')
        self.assertEqual(saved,{'version':'1.1.0','notes':'更新后的日志'})

    def test_busy_defers_and_dialog_controls_fit(self):
        self.app.process=object();self.s.show_version_notes();self.assertIsNone(self.s.welcome)
        self.app.process=None;self.root.after_cancel(self.s.announcement_timer)
        self.root.deiconify();self.s.show_version_notes();self.root.update()
        self.assertLessEqual(self.s.welcome.winfo_height(),440)
        self.assertGreaterEqual(self.s.ack_button.winfo_height(),self.s.ack_button.winfo_reqheight())
        self.assertLessEqual(self.s.ack_button.winfo_rooty()+self.s.ack_button.winfo_height(),self.s.welcome.winfo_rooty()+self.s.welcome.winfo_height())

    def test_plain_notes_and_single_bundled_version(self):
        self.assertEqual(plain_notes('## 更新\n- **更快**'),'更新\n• 更快')
        self.assertNotIn('恶意',plain_notes('<p>正常</p><script>恶意</script>',html=True))
        self.assertNotIn('1.0.0',bundled_notes());self.assertTrue(bundled_notes().strip())


if __name__=='__main__':unittest.main()
