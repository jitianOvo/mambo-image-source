import hashlib
import json
import re
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from catalog import SERIES, parse_models, parse_releases
from app import App
from test_catalog import FIXTURES
from test_downloader import Server, Handler, DATA, GZIP


class XiaomiGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=Server(('127.0.0.1',0),Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.base=f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join(timeout=3)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.cache=Path(self.temp.name)/'catalog';self.cache.mkdir()
        self.env=patch.dict('os.environ',{'MAMBO_CATALOG_CACHE':str(self.cache),'MAMBO_SOURCE_HEALTH':str(Path(self.temp.name)/'health.json')})
        self.env.start()
        html={name:(FIXTURES/(name+'.html')).read_text(encoding='utf-8') for name in ('series','rom','download')}
        self.models=parse_models(html['series'])
        self.model=next(m for m in self.models if m['codename']=='prague')
        self.releases=parse_releases(html['rom'],self.model)
        number=[0]
        def local_url(match):
            number[0]+=1
            return "window.open('"+self.base+f'/fast{number[0]}/'+match[1].rsplit('/',1)[-1]+"'"
        html['download']=re.sub(r"window\.open\('([^']+)'",local_url,html['download'])
        for url,name in [(SERIES,'series'),(self.model['url'],'rom'),(self.releases[0]['detail_url'],'download')]:
            path=self.cache/(hashlib.sha256(url.encode()).hexdigest()+'.json')
            path.write_text(json.dumps({'url':url,'fetched_at':time.time(),'html':html[name]},ensure_ascii=False),encoding='utf-8')
        self.root=tk.Tk();self.root.withdraw();self.app=App(self.root);self.panel=self.app.catalog_panel
        self.panel.models=self.models;self.panel.brand.set('红米');self.panel.filter_text.set('prague')
        self.panel.output.set(str(Path(self.temp.name)/'output'))
        self.panel.releases=self.releases;self.panel.render_releases()

    def tearDown(self):
        if self.panel.process is not None:
            self.panel.cancel();self.pump(lambda:self.panel.process is None)
        self.app.on_close();self.env.stop();self.temp.cleanup()

    def pump(self,condition,timeout=25):
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            self.root.update()
            if condition():return
            time.sleep(.02)
        self.fail('GUI task timed out')

    def select_kind(self,kind):
        index=next(i for i,r in enumerate(self.releases) if r['kind']==kind)
        self.panel.tree.selection_set(str(index));self.root.update();self.panel.selection_changed()

    def test_both_packages_real_worker_copies_link_without_output(self):
        for kind in ('recovery','fastboot'):
            with self.subTest(kind=kind):
                self.select_kind(kind)
                selected=self.panel.selected().copy()
                self.panel.output.set('')
                Handler.requests.clear()
                self.panel.copy_button.invoke()
                self.assertIsNotNone(self.panel.process)
                self.pump(lambda:self.panel.process is None)
                self.assertIsNone(self.panel.failure,self.panel.failure)
                self.assertIsNotNone(self.panel.result)
                link=self.root.clipboard_get()
                self.assertEqual(link,self.panel.result['url'])
                self.assertTrue(link.endswith('/'+selected['filename']))
                self.assertEqual(self.panel.status.get(),'直链已复制')
                self.assertFalse((Path(self.temp.name)/'output').exists())
                self.assertEqual(len(Handler.requests),2)
                self.assertTrue(all(header for _,header in Handler.requests))
                self.assertEqual(len(self.panel.mirrors.get_children()),5)
                self.assertEqual(float(self.panel.progress['value']),100)

    def test_catalog_partition_button_downloads_both_images(self):
        from test_extractor import fixture
        self.assertEqual(tuple(self.panel.part_combo['values']), ('init_boot', 'boot'))
        self.assertEqual([radio['text'] for radio in self.app.radios], ['init_boot', 'boot'])
        for label,part in [('init_boot','init_boot'),('boot','boot')]:
            with self.subTest(part=part):
                for path in self.cache.glob('*.json'):
                    data=json.loads(path.read_text(encoding='utf-8'))
                    if '/download/' in data['url']:
                        data['html']=re.sub(r'/(?:fast[0-9]+|payload-(?:boot|init_boot))/', '/payload-'+part+'/',data['html'])
                        path.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
                self.select_kind('recovery')
                self.panel.partition.set(label)
                self.panel.extract_button.invoke()
                self.pump(lambda:self.panel.process is None)
                self.assertIsNone(self.panel.failure,self.panel.failure)
                self.assertIsNotNone(self.panel.result)
                image=Path(self.panel.result['output'])
                self.assertEqual(image.name,part+'.img')
                self.assertEqual(image.read_bytes(),fixture(name=part.encode())[1])

    def test_clipboard_failure_does_not_claim_success(self):
        self.panel.package={'filename':'test.zip','mirrors':['https://test.invalid/test.zip']}
        with patch.object(self.panel,'clipboard_append',side_effect=tk.TclError('busy')):
            self.panel.handle({'event':'link','filename':'test.zip','url':'https://test.invalid/test.zip'})
        self.panel.handle({'event':'exit','code':0})
        self.assertIsNone(self.panel.result)
        self.assertEqual(self.panel.status.get(),'复制失败，请重试')
        self.assertEqual(float(self.panel.progress['value']),0)

    def test_cancelled_link_does_not_change_clipboard(self):
        self.root.clipboard_clear();self.root.clipboard_append('unchanged')
        self.panel.cancelled=True
        self.panel.handle({'event':'link','filename':'test.zip','url':'https://test.invalid/test.zip'})
        self.assertEqual(self.root.clipboard_get(),'unchanged')
        self.assertIsNone(self.panel.result)

    def test_filter_types_and_fastboot_extraction_disabled(self):
        self.assertEqual(len(self.panel.filtered_models),1)
        self.select_kind('fastboot')
        self.assertEqual(str(self.panel.extract_button['state']),'disabled')
        self.select_kind('recovery')
        self.assertEqual(str(self.panel.extract_button['state']),'normal')
        self.panel.kind.set('线刷 Fastboot');self.panel.render_releases()
        self.assertEqual(len(self.panel.tree.get_children()),9)

    def test_catalog_probe_and_cancel(self):
        self.panel.selected_task('probe')
        self.assertIsNotNone(self.panel.process)
        self.panel.cancel();self.pump(lambda:self.panel.process is None)
        self.assertIn('已停止',self.panel.status.get())
        self.panel.selected_task('probe');self.pump(lambda:self.panel.process is None)
        self.assertIsNone(self.panel.failure)
        self.assertEqual(len(self.panel.mirrors.get_children()),5)

    def test_firmware_search_and_empty_state(self):
        target=self.releases[0]
        self.panel.firmware_query.set(target['filename'].upper())
        self.root.update()
        self.assertEqual(len(self.panel.tree.get_children()),1)
        self.assertEqual(self.panel.selected()['filename'],target['filename'])
        self.panel.firmware_query.set('this-file-does-not-exist')
        self.root.update()
        self.assertEqual(self.panel.tree.get_children(),())
        self.assertIsNone(self.panel.selected())
        self.assertEqual(str(self.panel.copy_button['state']),'disabled')
        self.assertEqual(self.panel.empty_label['text'],'没有匹配的固件')
        self.panel.clear_button.invoke();self.root.update()
        self.assertEqual(len(self.panel.tree.get_children()),20)

    def test_search_combines_with_package_filter(self):
        self.panel.firmware_query.set('OS4.0.6 prague')
        self.root.update()
        self.assertEqual(len(self.panel.tree.get_children()),2)
        self.panel.kind.set('线刷包');self.panel.render_releases();self.root.update()
        self.assertEqual(len(self.panel.tree.get_children()),1)
        self.assertEqual(self.panel.selected()['kind'],'fastboot')
        self.panel.kind.set('全部');self.panel.firmware_query.set('OS4.0.5')
        self.root.update()
        for iid in self.panel.tree.get_children():
            self.assertNotIn('最新',self.panel.tree.item(iid,'values')[0])

    def test_brand_switch_clears_old_firmware(self):
        self.assertTrue(self.panel.tree.get_children())
        self.panel.brand.set('小米');self.root.update()
        self.assertEqual(self.panel.filtered_models,[])
        self.assertIsNone(self.panel.selected())
        self.assertEqual(str(self.panel.copy_button['state']),'disabled')
        self.panel.filter_text.set('');self.root.update()
        self.assertTrue(self.panel.filtered_models)
        self.assertTrue(all(x['model']['codename']==x['codename'] and x['brand']=='小米' for x in self.panel.info_by_code.values()))

    def test_user_interface_hides_technical_messages(self):
        self.panel.handle({'event':'log','message':'联网失败，使用过期缓存（不是最新结果）'})
        self.panel.handle({'event':'releases','data':self.releases})
        self.assertEqual(self.panel.status.get(),'显示已保存固件')
        self.panel.handle({'event':'phase','message':'读取 payload.bin HTTP Range 索引'})
        self.assertNotIn('HTTP',self.panel.status.get())
        self.assertNotIn('payload',self.panel.status.get())
        self.panel.handle({'event':'error','message':'HTTP 403 Forbidden'})
        self.panel.handle({'event':'exit','code':1})
        self.assertNotIn('403',self.panel.status.get())
        self.assertEqual(self.panel.routes.state(),'withdrawn')

    def test_cached_versions_render_without_worker_and_manual_refresh_bypasses(self):
        self.panel.catalog.releases(self.model)
        self.panel.releases=[];self.panel.tree.delete(*self.panel.tree.get_children())
        with patch.object(self.panel,'launch') as launch:
            self.panel.load_releases()
            launch.assert_not_called()
            self.assertEqual(len(self.panel.tree.get_children()),20)
            self.panel.versions_button.invoke()
            launch.assert_called_once_with('releases',{'model':self.model,'refresh':True})

    def test_repeated_selection_does_not_launch_duplicate_workers(self):
        from unittest.mock import sentinel
        self.panel.process=sentinel.active
        try:
            with patch.object(self.panel,'launch') as launch:
                for _ in range(5):self.panel.load_releases()
                launch.assert_not_called()
        finally:
            self.panel.process=None

    def test_repeat_link_and_routes_reuse_persistent_cache(self):
        self.select_kind('recovery')
        self.panel.copy_button.invoke();self.pump(lambda:self.panel.process is None)
        self.assertIsNone(self.panel.failure)
        first=self.root.clipboard_get()
        Handler.requests.clear()
        self.panel.copy_button.invoke();self.pump(lambda:self.panel.process is None)
        self.assertIsNone(self.panel.failure)
        self.assertEqual(self.root.clipboard_get(),first)
        self.assertEqual(Handler.requests,[])
        with patch.object(self.panel,'selected_task') as task:
            self.panel.probe_action()
            task.assert_not_called()
            self.assertEqual(len(self.panel.mirrors.get_children()),5)
            self.panel.recheck_button.invoke()
            task.assert_called_once_with('probe')

    def test_stale_versions_remain_visible_during_refresh(self):
        self.panel.catalog.releases(self.model)
        key,_=self.panel.catalog._identity('releases',self.model)
        saved=self.panel.catalog.peek('releases',self.model)
        self.panel.catalog.parsed.put('releases',key,saved['data'],fetched_at=time.time()-21601,
                                      source_mtime_ns=saved['source_mtime_ns'])
        self.panel.releases=[];self.panel.tree.delete(*self.panel.tree.get_children())
        with patch.object(self.panel,'launch') as launch:
            self.panel.load_releases()
            self.assertEqual(len(self.panel.tree.get_children()),20)
            launch.assert_called_once_with('releases',{'model':self.model,'refresh':False})

    def test_refresh_preserves_firmware_identity_after_reordering(self):
        self.select_kind('recovery')
        previous=self.panel.selected().copy()
        self.panel.show_releases(list(reversed(self.releases)))
        self.assertEqual(self.panel.selected(),previous)

    def test_switch_back_to_cached_model_displays_versions_immediately(self):
        self.panel.catalog.releases(self.model)
        self.panel.choose_model(None)
        self.assertFalse(self.panel.tree.get_children())
        with patch.object(self.panel,'launch') as launch:
            self.panel.choose_model(self.model['codename'])
            launch.assert_not_called()
        self.assertEqual(len(self.panel.tree.get_children()),20)

    def test_compact_layout_keeps_download_controls_visible(self):
        self.root.geometry('1080x740+30+30');self.root.deiconify();self.root.update()
        bottom=self.root.winfo_rooty()+self.root.winfo_height()
        self.assertLess(self.panel.extract_button.winfo_rootx(),self.panel.copy_button.winfo_rootx())
        self.assertEqual(self.panel.extract_button['text'],'下载分区')
        self.assertEqual(self.panel.extract_button['style'],'Accent.TButton')
        self.assertEqual(self.panel.copy_button['text'],'复制ROM链接')
        self.assertLess(self.panel.copy_button.winfo_width(),self.panel.extract_button.winfo_width())
        for widget in (self.panel.refresh_button,self.panel.extract_button,self.panel.copy_button,self.panel.open_button):
            self.assertTrue(widget.winfo_ismapped())
            self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),bottom)
        self.assertFalse(self.panel.progress.winfo_ismapped())
        self.panel.set_busy(True);self.root.update()
        self.assertTrue(self.panel.progress.winfo_ismapped())
        self.assertLessEqual(self.panel.progress.winfo_rooty()+self.panel.progress.winfo_height(),bottom)
        self.panel.set_busy(False)


if __name__=='__main__':unittest.main()
