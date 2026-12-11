import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from app import App
from brand_catalog import BRANDS, BrandCatalog, OPUS_BASE
from presentation import grouped_models


class BrandGuiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict('os.environ',{'MAMBO_CATALOG_CACHE':str(Path(self.temp.name)/'catalog'),
                                         'MAMBO_SOURCE_HEALTH':str(Path(self.temp.name)/'health.json')})
        self.env.start()
        self.root=tk.Tk();self.root.withdraw()
        self.app=App(self.root);self.panel=self.app.catalog_panel

    def tearDown(self):
        self.app.on_close();self.env.stop();self.temp.cleanup()

    def test_all_brand_buttons_and_lazy_load(self):
        self.assertEqual([b['text'] for b in self.panel.brand_buttons],list(BRANDS))
        with patch.object(self.panel,'launch') as launch:
            self.panel.select_brand('一加')
            launch.assert_called_once_with('models',{'refresh':False,'brand':'一加'})

    def test_cached_brand_switch_no_worker_and_mi_not_overwritten(self):
        c=self.panel.catalog.brands
        models=c.models('联想')
        mi={'brand':'小米','name':'Xiaomi 15','codename':'dada','url':'https://xiaomirom.com/rom/xiaomi-15-dada-china-fastboot-recovery-rom/'}
        self.panel.models=[mi]
        with patch.object(self.panel,'launch') as launch:
            self.panel.select_brand('联想')
            launch.assert_not_called()
        self.assertIn(mi,self.panel.models)
        self.assertEqual(len(self.panel.filtered_models),4)
        self.assertEqual(self.panel.filtered_models[0]['name'],'联想 Y700 五代')
        self.assertEqual(self.panel.region_text.get(),'联想官方')

    def test_opus_website_action_never_launches_resolver(self):
        model=BrandCatalog.model('iQOO','iQOO 15','数字系列','opusrom',website_only=True)
        release=BrandCatalog.release(model,'test','test',website_only=True)
        self.panel.show_releases([release])
        self.assertEqual(self.panel.copy_button['text'],'打开网站')
        self.assertEqual(str(self.panel.extract_button['state']),'disabled')
        self.assertEqual(str(self.panel.probe_button['state']),'disabled')
        with patch('xiaomi_ui.webbrowser.open',return_value=True) as opened, patch.object(self.panel,'launch') as launch:
            self.panel.copy_button.invoke()
            opened.assert_called_once_with(OPUS_BASE+'/')
            self.panel.selected_task('extract')
            launch.assert_not_called()

    def test_violet_partition_and_lenovo_copy_only(self):
        model=BrandCatalog.model('魅族','魅族 22','数字系列','violet')
        self.panel.show_releases([BrandCatalog.release(model,'Flyme 12','12')])
        self.assertEqual(str(self.panel.extract_button['state']),'normal')
        self.assertEqual(self.panel.copy_button['text'],'复制ROM链接')
        model=self.panel.catalog.brands.models('联想')[-1]
        self.panel.show_releases([BrandCatalog.release(model,'Tool','tool',kind='fastboot')])
        self.assertEqual(str(self.panel.extract_button['state']),'disabled')
        self.assertEqual(str(self.panel.copy_button['state']),'normal')

    def test_series_newer_first(self):
        models=[BrandCatalog.model('一加',name,series,'violet') for name,series in
                [('一加 13','数字系列'),('一加 16','数字系列'),('一加 Ace 6','ACE系列')]]
        grouped=grouped_models(models,'一加','')
        self.assertEqual([g[0] for g in grouped],['数字系列','Ace 系列'])
        self.assertEqual([r['label'] for r in grouped[0][1]],['一加 16','一加 13'])


if __name__=='__main__':unittest.main()
