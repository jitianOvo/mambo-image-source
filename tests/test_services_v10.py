import tempfile,tkinter as tk,unittest,time
from pathlib import Path
from unittest.mock import patch
from app import App
from app_info import AUTHOR_LINE,VERSION
from updates import Preferences


class ServicesUiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=tk.Tk();self.root.withdraw();self.app=App(self.root)
        self.services=self.app.services;self.services.preferences=Preferences(Path(self.temp.name)/'preferences.json')
    def tearDown(self):
        self.app.process=None;self.app.catalog_panel.process=None
        self.app.on_close();self.temp.cleanup()
    def labels(self,widget):
        found=[]
        for child in widget.winfo_children():
            try:found.append(str(child['text']))
            except tk.TclError:pass
            found.extend(self.labels(child))
        return found
    def test_author_footer_help_and_persisted_welcome_choice(self):
        self.root.deiconify()
        self.assertIn(AUTHOR_LINE,self.labels(self.root))
        self.services.show_about(True);self.root.update()
        w=self.services.welcome;self.assertIn('我知道了',self.labels(w))
        self.assert_controls_visible(w)
        self.root.tk.call(w.protocol('WM_DELETE_WINDOW'))
        self.assertEqual(self.services.preferences.get('acknowledged_version'),VERSION);self.assertIsNone(self.services.welcome)
        self.services.show_about();self.assertIsNotNone(self.services.welcome)
    def test_busy_does_not_show_automatic_update(self):
        self.app.process=object()
        self.services.events.put(('checked',({'status':'available','version':'1.1.0','notes':'变化'},False)))
        self.root.after_cancel(self.services.timer)
        self.services.poll()
        self.assertIsNone(self.services.window);self.assertIn('1.1.0',self.services.status.get())
    def test_source_cannot_overwrite_project_and_skip_is_saved(self):
        self.root.deiconify()
        self.services.available={'version':'1.1.0','notes':'一项更新'}
        with patch('app_services.FROZEN',False):self.services.show_update()
        self.root.update();self.assert_controls_visible(self.services.window)
        self.assertEqual(str(self.services.install_button['state']),'disabled')
        self.services.skip('1.1.0')
        self.assertEqual(self.services.preferences.get('skip_version'),'1.1.0');self.assertIsNone(self.services.available)
    def assert_controls_visible(self,window):
        window.update()
        def walk(widget):
            for child in widget.winfo_children():
                if child.winfo_class() in ('TButton','TCheckbutton','TProgressbar'):
                    self.assertTrue(child.winfo_ismapped(),str(child))
                    self.assertLessEqual(child.winfo_rooty()+child.winfo_height(),window.winfo_rooty()+window.winfo_height())
                walk(child)
        walk(window)
    def test_recent_auto_check_reuses_timestamp(self):
        self.services.preferences.set(last_update_check=time.time())
        with patch.object(self.services,'check') as check:
            self.services.auto_check();check.assert_not_called()

if __name__=='__main__':unittest.main()
