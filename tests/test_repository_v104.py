import json
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch
from app import App
from app_info import REPOSITORY_URL
from brand_catalog import BrandCatalog


class RepositoryButtonTests(unittest.TestCase):
    def setUp(self):
        self.root=tk.Tk();self.root.withdraw();self.app=App(self.root)
    def tearDown(self):self.app.on_close()

    def test_left_footer_button_opens_configured_repository(self):
        self.root.geometry('1080x740+20+20');self.root.deiconify();self.root.update()
        button=self.app.services.repository_button
        self.assertEqual(button['text'],'GitHub 仓库')
        self.assertTrue(button.winfo_ismapped())
        self.assertLess(button.winfo_rootx()-self.root.winfo_rootx(),40)
        self.assertLessEqual(button.winfo_rooty()+button.winfo_height(),self.root.winfo_rooty()+self.root.winfo_height())
        with patch('app_services.webbrowser.open',return_value=True) as opened:
            button.invoke();opened.assert_called_once_with(REPOSITORY_URL)

    def test_browser_failure_has_visible_feedback(self):
        for result in (False,OSError('missing browser')):
            with patch('app_services.webbrowser.open',side_effect=result if isinstance(result,Exception) else None,return_value=result):
                self.app.services.repository_button.invoke()
                self.assertEqual(self.app.services.status.get(),'未能打开浏览器')


class AllRegionsTests(unittest.TestCase):
    def test_same_version_in_different_regions_is_not_merged(self):
        with tempfile.TemporaryDirectory() as temp:
            catalog=BrandCatalog(temp)
            rows=[{'brand':'iQOO','deviceName':'iQOO Test','series':'数字','region':region,'versions':[{'version':'16.0.1'}]}
                  for region in ('国行','海外')]
            catalog.request=lambda url,**kw: ('window.ROMS_SUMMARY = '+json.dumps({'devices':rows})+';' if 'summary.js' in url
                else 'window.ROMS_DB = (window.ROMS_DB || []).concat('+json.dumps(rows)+');')
            models=catalog.models('iQOO');self.assertEqual(len(models),1)
            releases=catalog.releases(models[0]);self.assertEqual(len(releases),2)
            self.assertEqual({r['source_region'] for r in releases},{'国行','海外'})
            self.assertEqual(len({r['release_id'] for r in releases}),2)
            self.assertTrue(all(r['region']=='source' for r in releases))
            self.assertEqual(catalog.releases(models[0]),releases)


if __name__=='__main__':unittest.main()
