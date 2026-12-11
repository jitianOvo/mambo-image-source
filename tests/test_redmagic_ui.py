import tempfile,tkinter as tk,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from app import App
from brand_catalog import BRANDS,BrandCatalog
from direct_links import firmware_identity

class RedmagicTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.env=patch.dict('os.environ',{'MAMBO_CATALOG_CACHE':str(Path(self.temp.name)/'catalog')});self.env.start()
  self.root=tk.Tk();self.root.withdraw();self.app=App(self.root);self.panel=self.app.catalog_panel
 def tearDown(self):self.app.on_close();self.env.stop();self.temp.cleanup()
 def test_redmagic_uses_third_party_china_models_and_website_action(self):
  model=BrandCatalog.model('红魔','红魔 11 Pro','Pro 系列','opusrom',website_only=True,region_policy='version-china-v2',catalog_scope='all-devices-v3',china_versions=1)
  release=BrandCatalog.release(model,'V11.0.15MR3 · China','cn',website_only=True,region_policy='version-china-v2')
  self.panel.catalog.brands.cache.put('brand-models','红魔/devices-v3',[model])
  with patch.object(self.panel,'launch'):
   self.panel.select_brand('红魔')
  self.panel.show_releases([release])
  self.assertEqual(self.panel.model_title.get(),'红魔 11 Pro')
  self.assertEqual(str(self.panel.copy_button['text']),'打开网站')
  self.assertIn('在网站获取链接',self.panel.download_summary.get())
  self.assertEqual(str(self.panel.extract_button['state']),'disabled')
  with patch('xiaomi_ui.webbrowser.open',return_value=True) as opened:
   self.panel.selected_task('link');opened.assert_called_once()
 def test_layout_ten_brands_single_or_two_balanced_rows(self):
  self.assertEqual(len(BRANDS),10);self.assertIn('红魔',BRANDS)
  self.panel.arrange_brands(SimpleNamespace(width=1600))
  self.assertEqual({int(b.grid_info()['row']) for b in self.panel.brand_buttons},{0})
  self.panel.arrange_brands(SimpleNamespace(width=700))
  self.assertEqual([int(b.grid_info()['row']) for b in self.panel.brand_buttons],[0]*5+[1]*5)
 def test_minimum_window_buttons_visible(self):
  self.root.deiconify();self.root.geometry('1080x740+20+20');self.root.update()
  for widget in [*self.panel.brand_buttons,self.panel.extract_button,self.panel.open_button,self.panel.refresh_button]:
   self.assertTrue(widget.winfo_ismapped())
   self.assertLessEqual(widget.winfo_rootx()+widget.winfo_width(),self.root.winfo_rootx()+self.root.winfo_width())
   self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),self.root.winfo_rooty()+self.root.winfo_height())
 def test_direct_metadata_does_not_misclassify_all_nubia(self):
  self.assertEqual(firmware_identity('post-build=redmagic/NX_TEST/a:17/x/y:user/release-keys')['brand'],'红魔')
  self.assertEqual(firmware_identity('post-build=nubia/NX_TEST/a:17/x/y:user/release-keys')['brand'],'努比亚 / 红魔')

if __name__=='__main__':unittest.main()
