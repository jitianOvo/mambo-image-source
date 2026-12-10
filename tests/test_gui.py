import http.server
import re
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from app import App, make_command
from test_extractor import fixture


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True


class Handler(http.server.BaseHTTPRequestHandler):
    calls = []
    def log_message(self, *args):
        pass

    def do_GET(self):
        path = urlsplit(self.path).path
        self.calls.append((self.path, self.headers.get('Range')))
        if path.startswith('/redirect-vivo-'):
            self.send_response(302)
            self.send_header('Location', path.replace('/redirect-vivo-', '/vivo-')+'?token=unchanged%2Fvalue+data')
            self.end_headers()
            return
        if path.startswith('/vivo-'):
            from test_vivo import vivo_fixture
            archive, _ = vivo_fixture(b'boot' if path == '/vivo-boot.zip' else b'init_boot')
        elif path == '/signed.zip':
            from test_direct_links import branded_fixture
            archive, _ = branded_fixture('realme', 'RMX_TEST', b'boot')
        else:
            archive, _ = fixture(name=b'boot' if path == '/boot.zip' else b'init_boot')
        if self.path == '/slow.zip':
            time.sleep(3)
        start, end = map(int, re.fullmatch(r'bytes=(\d+)-(\d+)', self.headers['Range']).groups())
        if self.path == '/no-range.zip':
            self.send_response(200)
        else:
            self.send_response(206)
            self.send_header('Content-Range', f'bytes {start}-{end}/{len(archive)}')
        self.send_header('Content-Length', str(end - start + 1))
        self.send_header('ETag', 'fixture-v1')
        self.end_headers()
        try:
            self.wfile.write(archive[start:end + 1])
        except (ConnectionError, OSError):
            pass


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = Server(('127.0.0.1', 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root)
        self.directory = tempfile.TemporaryDirectory()
        self.app.output.set(self.directory.name)

    def tearDown(self):
        if self.app.process is not None:
            self.app.cancel()
            self.pump(lambda: self.app.process is None)
        if not self.app.destroyed:
            self.app.on_close()
        self.directory.cleanup()

    def pump(self, condition, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if condition():
                return
            time.sleep(0.02)
        self.fail('UI task did not finish within timeout')

    def test_gui_both_partitions(self):
        for partition in ('boot', 'init_boot'):
            with self.subTest(partition=partition):
                self.app.partition.set(partition)
                self.app.url.set(self.base + f'/{partition}.zip')
                self.app.start_button.invoke()
                self.assertIsNotNone(self.app.process)
                self.assertEqual(str(self.app.start_button['state']), 'disabled')
                self.pump(lambda: self.app.process is None)
                self.assertIsNotNone(self.app.result)
                self.assertTrue(Path(self.app.result['output']).is_file())
                self.assertEqual(Path(self.app.result['output']).name, f'{partition}.img')
                self.assertEqual(float(self.app.progress['value']), 100)
                self.assertEqual(str(self.app.start_button['state']), 'normal')

    def test_cancel_then_retry(self):
        self.app.url.set(self.base + '/slow.zip')
        self.app.start()
        self.app.cancel_button.invoke()
        self.pump(lambda: self.app.process is None)
        self.assertIn('已停止', self.app.status.get())
        self.assertIsNone(self.app.result)
        self.app.url.set(self.base + '/init_boot.zip')
        self.app.start()
        self.pump(lambda: self.app.process is None)
        self.assertIsNotNone(self.app.result)

    def test_failure_then_retry(self):
        self.app.url.set(self.base + '/no-range.zip')
        self.app.start()
        self.pump(lambda: self.app.process is None)
        self.assertIn('失败', self.app.status.get())
        self.assertIsNotNone(self.app.failure)
        self.app.url.set(self.base + '/init_boot.zip')
        self.app.start()
        self.pump(lambda: self.app.process is None)
        self.assertIsNotNone(self.app.result)

    def test_invalid_input(self):
        self.app.url.set('not a url')
        self.app.start()
        self.assertIsNone(self.app.process)
        self.assertEqual(self.app.status.get(), '启动失败')
        with self.assertRaises(ValueError):
            make_command(self.base, 'output', 'system', 256)

    def test_close_running_task(self):
        self.app.url.set(self.base + '/slow.zip')
        self.app.start()
        with patch('app.messagebox.askyesno', return_value=True):
            self.app.on_close()
        self.pump(lambda: self.app.destroyed)
        self.assertIsNone(self.app.process)

    def test_parse_signed_link_then_download_available_partition(self):
        url=self.base+'/signed.zip?sign=abc&Signature=%2Ftest%3D&Expires=1999999999'
        self.app.url.set('[固件]('+url.replace('&','\\&')+')')
        self.app.output.set('')
        self.app.parse_button.invoke()
        self.pump(lambda:self.app.process is None)
        self.assertIsNone(self.app.failure,self.app.failure)
        self.assertEqual(self.app.parsed_info['brand'],'真我')
        self.assertEqual(self.app.partition.get(),'boot')
        self.assertIn('RMX_TEST',self.app.info_text.get())
        self.assertEqual(str(self.app.radios[0]['state']),'disabled')
        self.assertEqual(str(self.app.radios[1]['state']),'normal')
        self.assertEqual(list(Path(self.directory.name).iterdir()),[])
        self.app.output.set(self.directory.name)
        self.app.start_button.invoke();self.pump(lambda:self.app.process is None)
        self.assertIsNotNone(self.app.result,self.app.failure)
        self.assertEqual(Path(self.app.result['output']).name,'boot.img')
        self.app.url.set(self.base+'/init_boot.zip')
        self.assertIsNone(self.app.parsed_info)
        self.assertEqual(str(self.app.radios[0]['state']),'normal')

    def test_parse_cancel_and_retry(self):
        self.app.url.set(self.base+'/slow.zip')
        self.app.parse_button.invoke();self.app.cancel_button.invoke()
        self.pump(lambda:self.app.process is None)
        self.assertIsNone(self.app.parsed_info)
        self.assertIn('已停止',self.app.status.get())
        self.app.url.set(self.base+'/boot.zip')
        self.app.parse_button.invoke();self.pump(lambda:self.app.process is None)
        self.assertEqual(self.app.partition.get(),'boot')

    def test_parse_error_and_expired_message(self):
        self.app.url.set(self.base+'/no-range.zip')
        self.app.parse_button.invoke();self.pump(lambda:self.app.process is None)
        self.assertEqual(self.app.status.get(),'解析失败')
        self.app.handle_event({'event':'error','message':'链接已过期，请粘贴新直链'})
        self.app.handle_event({'event':'exit','code':1})
        self.assertIn('链接已过期',self.app.result_text.get())

    def test_direct_link_controls_visible_at_minimum_size(self):
        self.app.notebook.select(1);self.root.geometry('1080x740+30+30')
        self.root.deiconify();self.root.update()
        bottom=self.root.winfo_rooty()+self.root.winfo_height()
        for widget in [self.app.parse_button,self.app.start_button,*self.app.radios,self.app.progress]:
            self.assertTrue(widget.winfo_ismapped())
            self.assertLessEqual(widget.winfo_rooty()+widget.winfo_height(),bottom)

    def test_vivo_redirect_parse_and_zstd_download(self):
        self.app.url.set(self.base+'/redirect-vivo-init_boot.zip')
        self.app.parse_button.invoke();self.pump(lambda:self.app.process is None)
        self.assertIsNone(self.app.failure,self.app.failure)
        self.assertEqual(self.app.parsed_info['brand'],'vivo / iQOO')
        self.assertEqual(self.app.parsed_info['model'],'PD_TEST')
        self.assertEqual(self.app.parsed_info['version'],'PD_TEST_A_16.0')
        self.assertEqual(self.app.partition.get(),'init_boot')
        self.app.start_button.invoke();self.pump(lambda:self.app.process is None)
        self.assertIsNotNone(self.app.result,self.app.failure)
        self.assertEqual(Path(self.app.result['output']).read_bytes(),fixture(kind=14)[1])


if __name__ == '__main__':
    unittest.main()
