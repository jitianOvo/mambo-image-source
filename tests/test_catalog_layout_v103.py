import json
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from app import App
from brand_catalog import BrandCatalog
from presentation import grouped_models


class CompleteRedmagicTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.catalog=BrandCatalog(self.temp.name)
        self.rows=json.loads((Path(__file__).parent/'fixtures/redmagic_devices.json').read_text(encoding='utf-8'))
        self.calls=[]
        def request(url,**kw):
            self.calls.append(url)
            return 'window.ROMS_DB = (window.ROMS_DB || []).concat('+json.dumps(self.rows)+');'
        self.catalog.request=request
    def tearDown(self):self.temp.cleanup()

    def test_all_source_devices_visible_without_inventing_domestic_packages(self):
        models=self.catalog.models('红魔')
        self.assertEqual(len(models),25)
        self.assertEqual(len({m['codename'] for m in models}),25)
        self.assertEqual(len([m for m in models if m['china_versions']]),2)
        groups=dict(grouped_models(models,'红魔'))
        self.assertEqual(len(groups['Air 系列']),2);self.assertEqual(len(groups['平板系列']),2)
        total=0
        for model in models:
            versions=self.catalog.releases(model)
            self.assertEqual(bool(versions),bool(model['china_versions']))
            self.assertTrue(all('China' in r['version'] for r in versions))
            total+=len(versions)
        self.assertEqual(total,2);self.assertEqual(len(self.calls),1)

    def test_v102_two_model_cache_is_not_reused(self):
        self.catalog.cache.put('brand-models','红魔/china-v2',[])
        self.assertIsNone(self.catalog.peek('models','红魔'))
        self.assertEqual(len(self.catalog.models('红魔')),25)
        self.assertEqual(len(self.catalog.models('红魔')),25);self.assertEqual(len(self.calls),1)


class CatalogSpaceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict('os.environ',{'MAMBO_CATALOG_CACHE':str(Path(self.temp.name)/'catalog')});self.env.start()
        self.root=tk.Tk();self.root.withdraw();self.app=App(self.root);self.p=self.app.catalog_panel
        model=BrandCatalog.model('一加','一加 13','数字系列','violet')
        self.rows=[BrandCatalog.release(model,f'17.0.{20-i}','id'+str(i)) for i in range(20)]
        self.p.show_releases(self.rows)
        self.root.geometry('1180x800+20+20');self.root.deiconify();self.root.update()
    def tearDown(self):
        self.p.process=None;self.app.on_close();self.env.stop();self.temp.cleanup()
    def full_visible_rows(self):
        return sum(bool(box:=self.p.tree.bbox(item)) and box[1]+box[3]<=self.p.tree.winfo_height()
                   for item in self.p.tree.get_children())

    def test_idle_list_uses_space_and_scales(self):
        self.assertFalse(self.p.task_area.winfo_ismapped())
        self.assertFalse(self.p.progress.winfo_ismapped())
        self.assertGreaterEqual(self.full_visible_rows(),8)
        self.root.geometry('1080x740+20+20');self.root.update()
        self.assertGreaterEqual(self.full_visible_rows(),6)
        for button in (self.p.extract_button,self.p.open_button,self.p.copy_button):
            self.assertGreaterEqual(button.winfo_height(),button.winfo_reqheight())
            self.assertLessEqual(button.winfo_rooty()+button.winfo_height(),self.root.winfo_rooty()+self.root.winfo_height())

    def test_transfer_visible_and_failure_survives_idle(self):
        self.p.set_busy(True)
        self.p.handle({'event':'download','total':1000,'completed':500,'downloaded':500,'speed':200})
        self.root.update();self.assertTrue(self.p.progress.winfo_ismapped())
        self.assertEqual(float(self.p.progress['value']),50)
        self.p.handle({'event':'error','message':'连接超时'})
        self.p.handle({'event':'exit','code':1});self.root.update()
        self.assertTrue(self.p.task_area.winfo_ismapped());self.assertFalse(self.p.progress.winfo_ismapped())
        self.assertIn('超时',self.p.display_status.get())
        self.p.tree.selection_set('1');self.p.selection_changed();self.root.update()
        self.assertFalse(self.p.task_area.winfo_ismapped())

    def test_missing_china_firmware_is_explained_inside_table(self):
        model=BrandCatalog.model('红魔','红魔 10 Air','Air 系列','opusrom',website_only=True,
            region_policy='version-china-v2',catalog_scope='all-devices-v3',china_versions=0)
        self.p.models=[model]
        with patch.object(self.p,'launch'):
            self.p.select_brand('红魔')
        self.p.show_releases([]);self.root.update()
        self.assertTrue(self.p.empty_label.winfo_ismapped())
        self.assertIn('暂无国行固件',self.p.empty_label['text'])
        self.assertEqual(str(self.p.extract_button['state']),'disabled')
        self.assertEqual(str(self.p.copy_button['state']),'disabled')


if __name__=='__main__':unittest.main()
