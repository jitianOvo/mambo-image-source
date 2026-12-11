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
 def test_catalog_gap_never_queries_global_or_reads_old_cache(self):
  catalog=self.panel.catalog.brands
  overseas=BrandCatalog.model('红魔','红魔 11 Pro','Pro 系列','opusrom',website_only=True)
  catalog.cache.put('brand-models','红魔',[overseas])
  with patch.object(catalog,'request',side_effect=AssertionError('No overseas query')):
   self.assertEqual(catalog.models('红魔'),[]);self.assertIsNone(catalog.peek('models','红魔'))
  self.assertFalse(catalog.last_status['available'])
 def test_redmagic_shows_gap_not_old_release_and_does_not_launch(self):
  model=BrandCatalog.model('一加','一加 16','数字系列','violet')
  self.panel.show_releases([BrandCatalog.release(model,'17.0','17.0')])
  with patch.object(self.panel,'launch') as launch:
   self.panel.select_brand('红魔');self.panel.load_models(refresh=True)
   self.panel.selected_task('extract');self.panel.selected_task('link');launch.assert_not_called()
  self.assertEqual(self.panel.model_title.get(),'红魔');self.assertEqual(self.panel.region_text.get(),'仅限国行')
  self.assertIn('暂无已核实',self.panel.status.get());self.assertEqual(self.panel.tree.get_children(),())
  for b in (self.panel.copy_button,self.panel.extract_button,self.panel.probe_button):self.assertEqual(str(b['state']),'disabled')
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
 def test_switch_back_removes_gap_message(self):
  self.panel.catalog.brands.models('联想');self.panel.select_brand('红魔');self.panel.select_brand('联想')
  self.assertEqual(self.panel.region_text.get(),'联想官方');self.assertNotIn('国行直链',self.panel.download_summary.get())
 def test_direct_metadata_does_not_misclassify_all_nubia(self):
  self.assertEqual(firmware_identity('post-build=redmagic/NX_TEST/a:17/x/y:user/release-keys')['brand'],'红魔')
  self.assertEqual(firmware_identity('post-build=nubia/NX_TEST/a:17/x/y:user/release-keys')['brand'],'努比亚 / 红魔')

if __name__=='__main__':unittest.main()
