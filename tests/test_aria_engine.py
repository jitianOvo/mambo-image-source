import http.server
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import aria_engine as engine
from extractor import Remote, extract, PartitionUnavailable
from test_extractor import fixture, transport

MIB=1048576


class RangeServer(http.server.ThreadingHTTPServer):
    daemon_threads=True


class RangeHandler(http.server.BaseHTTPRequestHandler):
    records=[]
    active=0
    peak=0
    mode='normal'
    lock=threading.Lock()
    def log_message(self,*args):pass
    def do_GET(self):
        match=re.fullmatch(r'bytes=(\d+)-(\d+)',self.headers.get('Range',''))
        if not match:self.send_error(400);return
        start,end=map(int,match.groups())
        with self.lock:
            self.records.append((start,end))
            type(self).active+=1;type(self).peak=max(self.peak,self.active)
        try:
            if not ((16*MIB<=start<=end<20*MIB) or (48*MIB<=start<=end<52*MIB)):
                self.send_error(416);return
            if self.headers.get('Referer')!='https://origin.example/':self.send_error(403);return
            self.send_response(200 if self.mode=='ignore' else 206)
            self.send_header('Content-Length',str(end-start+1))
            self.send_header('Content-Range',f'bytes {start}-{end}/{64*MIB}')
            self.send_header('ETag','"changed"' if self.mode=='changed' else '"fixture"')
            self.end_headers()
            remaining=end-start+1
            while remaining:
                count=min(65536,remaining)
                time.sleep(.01)
                self.wfile.write((b'A' if start<20*MIB else b'B')*count)
                remaining-=count
        except (OSError,ConnectionError):pass
        finally:
            with self.lock:type(self).active-=1


class EngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=RangeServer(('127.0.0.1',0),RangeHandler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.url=f'http://127.0.0.1:{cls.server.server_port}/firmware.zip'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join(timeout=3)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.events=[]
        RangeHandler.mode='normal';RangeHandler.records.clear();RangeHandler.peak=0
        scheduler=SimpleNamespace(headers={'Referer':'https://origin.example/'})
        self.remote=SimpleNamespace(total=0,size=64*MIB,etag='"fixture"',request_url=self.url,
                                    budget=32*MIB,ranges=[],scheduler=scheduler,
                                    sources=[{'url':self.url,'size':64*MIB,'etag':'"fixture"'}],
                                    notify=lambda e,**k:self.events.append((e,k)))
        # Error tests must not attempt a fake mirror.
        scheduler.fail=lambda *a:None
        def exhausted(*a):raise OSError('没有其他线路')
        scheduler.next_source=exhausted

    def tearDown(self):self.temp.cleanup()

    def aria(self):
        executable=engine.engine_path()
        if not executable:self.skipTest('Install aria2 or set MAMBO_ARIA2 to run real engine tests')
        return executable

    def test_real_aria_parallel_selected_ranges_only_and_exact_bytes(self):
        file=engine.download(self.remote,[(16*MIB,4*MIB),(48*MIB,4*MIB)],self.temp.name,self.aria())
        self.assertEqual(file.read_bytes(),b'A'*(4*MIB)+b'B'*(4*MIB))
        self.assertGreaterEqual(RangeHandler.peak,2)
        self.assertLessEqual(self.remote.total,self.remote.budget)
        self.assertLess(self.remote.total,self.remote.size//2)
        progress=[k for e,k in self.events if e=='download']
        self.assertEqual(progress[-1]['completed'],8*MIB)
        self.assertTrue(any(0<k['completed']<k['total'] for k in progress))
        self.assertTrue(all(k['completed']<=k['total'] for k in progress))
        self.assertTrue(all(16*MIB<=a<=b<20*MIB or 48*MIB<=a<=b<52*MIB for a,b in RangeHandler.records))

    def test_ignored_range_and_changed_identity_are_rejected(self):
        for mode in ('ignore','changed'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                RangeHandler.mode=mode
                with self.assertRaises(OSError):
                    engine.download(self.remote,[(16*MIB,MIB)],folder,self.aria())
                self.assertEqual(self.remote.total,0)

    def test_shared_budget_is_reserved_across_threads(self):
        self.remote.budget=MIB
        bridge=engine.Bridge(self.remote,[(16*MIB,MIB)])
        errors=[]
        def request():
            try:bridge.upstream(16*MIB,MIB)
            except ValueError as exc:errors.append(exc)
        threads=[threading.Thread(target=request) for _ in range(4)]
        for thread in threads:thread.start()
        for thread in threads:thread.join()
        self.assertEqual(self.remote.total,MIB)
        self.assertEqual(len(errors),3)
        self.assertEqual(bridge.reserved,0)

    def test_missing_partition_never_starts_aria(self):
        archive,_=fixture(name=b'boot')
        cls=engine.accelerated_class(Remote)
        with patch('extractor.urllib.request.urlopen',transport(archive)),patch.object(engine,'download') as run:
            with self.assertRaises(PartitionUnavailable) as caught:
                extract('https://fixture.invalid/a.zip',self.temp.name,remote_factory=cls)
        run.assert_not_called()
        self.assertEqual(caught.exception.available,['boot'])
        self.assertFalse(list(Path(self.temp.name).iterdir()))

    def test_missing_engine_uses_existing_range_reader(self):
        archive,image=fixture()
        cls=engine.accelerated_class(Remote)
        with patch('extractor.urllib.request.urlopen',transport(archive)),patch.object(engine,'engine_path',return_value=None):
            extract('https://fixture.invalid/a.zip',self.temp.name,notify=self.remote.notify,remote_factory=cls)
        self.assertEqual((Path(self.temp.name)/'init_boot.img').read_bytes(),image)
        self.assertTrue(any(e=='engine' and k['name']=='内置引擎' for e,k in self.events))

    def test_stop_owned_worker_stops_child(self):
        if os.name!='nt':self.skipTest('Windows process-tree check')
        marker=Path(self.temp.name)/'child.pid'
        script='import subprocess,sys,time,pathlib;p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"]);pathlib.Path(sys.argv[1]).write_text(str(p.pid));time.sleep(60)'
        process=subprocess.Popen([sys.executable,'-c',script,str(marker)],creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline=time.monotonic()+5
            while not marker.exists() and time.monotonic()<deadline:time.sleep(.05)
            self.assertTrue(marker.exists())
            child=int(marker.read_text())
            engine.stop_process(process);process.wait(timeout=5)
            import ctypes
            kernel=ctypes.windll.kernel32
            kernel.OpenProcess.restype=ctypes.c_void_p
            handle=kernel.OpenProcess(0x1000,False,child)
            if handle:
                code=ctypes.c_ulong()
                kernel.GetExitCodeProcess.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_ulong)]
                kernel.GetExitCodeProcess(handle,ctypes.byref(code))
                kernel.CloseHandle.argtypes=[ctypes.c_void_p];kernel.CloseHandle(handle)
                self.assertNotEqual(code.value,259)
        finally:
            if process.poll() is None:engine.stop_process(process)

    def test_cleanup_rejects_outside_paths(self):
        with self.assertRaises(ValueError):engine.cleanup_job(self.temp.name)
        self.assertTrue(Path(self.temp.name).is_dir())

    def test_uses_working_mirror_selected_during_metadata_reads(self):
        good=self.remote.sources[0]
        bad={**good,'url':'https://unavailable.example/rom.zip'}
        self.remote.sources=[bad,good]
        self.remote.failed={bad['url']}
        bridge=engine.Bridge(self.remote,[(16*MIB,MIB)])
        self.assertEqual(bridge.source['url'],good['url'])


if __name__=='__main__':unittest.main()
