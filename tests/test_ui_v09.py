import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from tkinter import ttk

from app import App
from brand_catalog import BrandCatalog
from download_status import download_text


class ModernUiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict('os.environ',{'MAMBO_CATALOG_CACHE':str(Path(self.temp.name)/'catalog')})
        self.env.start()
        self.root=tk.Tk();self.root.withdraw();self.app=App(self.root);self.panel=self.app.catalog_panel

    def tearDown(self):self.app.on_close();self.env.stop();self.temp.cleanup()

    def test_theme_and_focus_layout_and_rom_label(self):
        style=ttk.Style(self.root)
        self.assertEqual(style.theme_use(),'sun-valley-light')
        for name in ('TButton','Accent.TButton','TRadiobutton','TNotebook.Tab'):
            self.assertNotIn('focus',repr(style.layout(name)).lower())
        self.assertEqual(self.panel.copy_button['text'],'复制ROM链接')
        from app_info import VERSION
        self.assertIn(VERSION,self.root.title())

    def test_both_pages_show_numeric_progress_and_rate(self):
        event={'event':'download','engine':'aria2','completed':4*1048576,'total':8*1048576,
               'downloaded':5*1048576,'speed':2*1048576,'eta':2,'connections':4,'value':45}
        start={'event':'engine','name':'aria2 · 最多 4 路'}
        self.app.handle_event(start);self.panel.handle(start)
        for page in (self.app,self.panel):
            self.assertNotIn('aria2',page.download_summary.get().lower())
        self.app.handle_event(event);self.panel.handle(event)
        for progress,text in ((self.app.progress,self.app.download_summary),(self.panel.progress,self.panel.download_summary)):
            self.assertEqual(float(progress['value']),50)
            self.assertNotIn('aria2',text.get().lower())
            self.assertIn('50%',text.get())
            self.assertIn('4.0 MiB / 8.0 MiB',text.get())
            self.assertIn('2.0 MiB/s',text.get())
            self.assertIn('0:02',text.get())

    def test_catalog_absence_is_not_error_and_is_remembered_for_release(self):
        model=BrandCatalog.model('一加','一加 9','数字系列','violet')
        release=BrandCatalog.release(model,'Android 13','v13')
        self.panel.show_releases([release])
        self.panel.handle({'event':'unavailable','partition':'init_boot','available':['boot'],
                           'message':'此固件没有 init_boot 分区，请选择 boot'})
        self.panel.handle({'event':'exit','code':0})
        self.assertIsNone(self.panel.failure)
        self.assertEqual(self.panel.partition.get(),'boot')
        self.assertEqual(tuple(self.panel.part_combo['values']),('boot',))
        self.assertIn('请选择 boot',self.panel.status.get())
        self.panel.selection_changed()
        self.assertEqual(tuple(self.panel.part_combo['values']),('boot',))
        other={**release,'version':'Other'}
        self.panel.show_releases([other])
        self.assertIn('init_boot',self.panel.part_combo['values'])

    def test_direct_absence_does_not_report_failed_or_write_output(self):
        self.app.action='extract'
        self.app.handle_event({'event':'unavailable','partition':'init_boot','available':['boot'],
                               'message':'此固件没有 init_boot 分区，请选择 boot'})
        self.app.handle_event({'event':'exit','code':0})
        self.assertIsNone(self.app.failure)
        self.assertEqual(self.app.status.get(),'此固件没有 init_boot')
        self.assertEqual(str(self.app.radios[0]['state']),'disabled')
        self.assertEqual(str(self.app.radios[1]['state']),'normal')
        self.assertEqual(self.app.partition.get(),'boot')

    def test_unknown_speed_and_eta_are_readable(self):
        self.assertIn('计算中',download_text({'total':8*1048576}))
        self.assertNotIn('nan',download_text({'total':0,'completed':0}))


if __name__=='__main__':unittest.main()
