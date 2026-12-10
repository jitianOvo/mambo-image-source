import gzip
import hashlib
import http.server
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import downloader as module
from source_health import SourceHealth

DATA=b'PK\x03\x04'+bytes(range(256))*2048
GZIP=gzip.compress(bytes(range(256))*2048)


class Server(http.server.ThreadingHTTPServer):
    daemon_threads=True


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    requests=[]
    def do_GET(self):
        self.requests.append((self.path,self.headers.get('Range')))
        data=GZIP if self.path.endswith('.tgz') else DATA
        if self.path.startswith('/payload'):
            from test_extractor import fixture
            data,_=fixture(name=b'boot' if self.path.startswith('/payload-boot') else b'init_boot')
        if self.path.startswith('/different'):
            data=data[:100]+b'X'+data[101:]
        if self.path.startswith('/bad'):
            self.send_error(503); return
        start,end=map(int,re.fullmatch(r'bytes=(\d+)-(\d+)',self.headers['Range']).groups())
        if self.path.startswith('/payload-flaky') and (start,end)==(0,0):
            self.send_error(503);return
        end=min(end,len(data)-1)
        if self.path.startswith('/flaky') and 0<start<len(data)-module.TAIL and end-start+1<=65536:
            self.send_error(503); return
        if self.path.startswith('/slow'): time.sleep(0.08)
        if self.path.startswith('/whole'):
            self.send_response(200); self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            try: self.wfile.write(data)
            except OSError: pass
            return
        self.send_response(206)
        self.send_header('Content-Length',str(end-start+1))
        self.send_header('Content-Range',f'bytes {start}-{end}/{len(data)}')
        self.send_header('ETag','test-v1'); self.end_headers()
        try: self.wfile.write(data[start:end+1])
        except OSError: pass


class MirrorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=Server(('127.0.0.1',0),Handler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True); cls.thread.start()
        cls.base=f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join(timeout=3)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'MAMBO_SOURCE_HEALTH':str(Path(self.temp.name)/'health.json')})
        self.env.start()
        Handler.requests.clear()

    def tearDown(self):
        self.env.stop();self.temp.cleanup()

    def test_ranking_and_bad_source(self):
        events=[]
        ranked=module.rank_mirrors([self.base+'/bad.zip',self.base+'/slow.zip',self.base+'/fast.zip'],lambda e,**k:events.append((e,k)))
        self.assertTrue(ranked[0]['url'].endswith('/fast.zip'))
        self.assertEqual(len(ranked),2)
        self.assertTrue(any(k.get('status')=='不可用' for _,k in events))

    def test_probe_both_formats_is_bounded(self):
        for path in ('/fast.zip','/fast.tgz'):
            with self.subTest(path=path):
                report=module.probe(self.base+path)
                self.assertTrue(report['range'])
                self.assertLessEqual(report['probe_bytes'],module.SAMPLE+module.TAIL)
        self.assertTrue(all(header for _,header in Handler.requests))
        self.assertEqual(len(Handler.requests),4)

    def test_ignored_range_never_reads_whole_rom(self):
        report=module.probe(self.base+'/whole.zip')
        self.assertFalse(report['range'])
        self.assertEqual(report['probe_bytes'],module.SAMPLE)
        self.assertGreater(len(DATA),report['probe_bytes'])
        with self.assertRaises(OSError):
            module.rank_mirrors([self.base+'/whole.zip'],require_range=True)

    def test_primary_then_lazy_partition_failover(self):
        from extractor import extract
        from test_extractor import fixture
        urls=[self.base+'/payload-flaky.zip',self.base+'/payload-good.zip']
        scheduler=module.SourceScheduler(urls,require_range=True)
        primary=scheduler.next_source()
        self.assertTrue(all('/payload-flaky' in path for path,_ in Handler.requests))
        remote=module.pooled_remote_class()
        with tempfile.TemporaryDirectory() as directory:
            report=extract(primary['url'],directory,notify=lambda *a,**k:None,
                remote_factory=lambda url,budget,notify:remote([primary],budget,notify,scheduler))
            _,expected=fixture()
            self.assertEqual((Path(directory)/'init_boot.img').read_bytes(),expected)
            self.assertTrue(report['payload_partition_hash_verified'])
        requests=[header for path,header in Handler.requests if '/payload-flaky' in path]
        self.assertEqual(requests.count('bytes=0-0'),1)
        self.assertEqual(len(requests),3)
        self.assertFalse(scheduler.health.available(urls[0]))

    def test_different_content_excluded(self):
        original=module.probe
        def controlled(url):
            result=original(url);result['speed']=1e9 if '/fast' in url else 1
            return result
        with patch.object(module,'probe',side_effect=controlled):
            ranked=module.rank_mirrors([self.base+'/fast.zip',self.base+'/different.zip'])
        self.assertEqual(len(ranked),1)

    def test_pooled_partition_extraction_fallback(self):
        from extractor import extract
        from test_extractor import fixture
        sources=[module.probe(self.base+'/payload-flaky.zip'),module.probe(self.base+'/payload-good.zip')]
        sources[0]['speed']=1e9;sources[1]['speed']=1e6
        remote=module.pooled_remote_class()
        events=[]
        with tempfile.TemporaryDirectory() as directory:
            report=extract(sources[0]['url'],directory,notify=lambda e,**k:events.append((e,k)),
                remote_factory=lambda url,budget,notify:remote(sources,budget,notify))
            _,expected=fixture()
            self.assertEqual((Path(directory)/'init_boot.img').read_bytes(),expected)
            self.assertTrue(report['payload_partition_hash_verified'])
            self.assertTrue(any('自动切源' in k.get('message','') for _,k in events))


if __name__=='__main__':unittest.main()
