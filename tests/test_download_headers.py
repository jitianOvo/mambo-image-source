import re
import tempfile
import threading
import unittest
from pathlib import Path

from downloader import SourceScheduler, ProbeCache, pooled_remote_class, SAMPLE, TAIL
from extractor import extract
from source_health import SourceHealth
from test_downloader import Server, Handler
from test_extractor import fixture


HEADERS={'User-Agent':'ROM Client','Referer':'https://www.flyme.com/firmware.html'}


class ProtectedHandler(Handler):
    seen=[]

    def do_GET(self):
        self.seen.append(dict(self.headers))
        if any(self.headers.get(k)!=v for k,v in HEADERS.items()):
            self.send_error(403);return
        if not self.path.endswith('.7z'):
            return super().do_GET()
        data=b'7z\xbc\xaf\x27\x1c'+bytes(400000)
        start,end=map(int,re.fullmatch(r'bytes=(\d+)-(\d+)',self.headers['Range']).groups())
        end=min(end,len(data)-1)
        self.send_response(206)
        self.send_header('Content-Length',str(end-start+1))
        self.send_header('Content-Range',f'bytes {start}-{end}/{len(data)}')
        self.end_headers();self.wfile.write(data[start:end+1])


class HeaderDownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server=Server(('127.0.0.1',0),ProtectedHandler)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.base=f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown();cls.server.server_close();cls.thread.join(timeout=3)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.health=SourceHealth(Path(self.temp.name)/'health.json')
        ProtectedHandler.seen.clear()

    def tearDown(self):self.temp.cleanup()

    def test_required_headers_survive_probe_recheck_and_partition_reads(self):
        for part in ('boot','init_boot'):
            url=self.base+'/payload-'+part+'/file.zip'
            scheduler=SourceScheduler([url],headers=HEADERS,health=self.health,require_range=True)
            primary=scheduler.next_source()
            self.assertEqual(len(scheduler.recheck()),1)
            remote=pooled_remote_class()
            extract(url,Path(self.temp.name)/part,1048576,part,lambda *a,**k:None,
                    remote_factory=lambda u,b,n:remote([primary],b,n,scheduler))
            self.assertEqual((Path(self.temp.name)/part/(part+'.img')).read_bytes(),fixture(name=part.encode())[1])
        self.assertGreater(len(ProtectedHandler.seen),4)
        self.assertTrue(all(h.get('Range') for h in ProtectedHandler.seen))

    def test_probe_cache_separates_required_headers(self):
        url=self.base+'/firmware.zip'
        result=SourceScheduler([url],headers=HEADERS,health=self.health).next_source()
        self.assertIsNotNone(ProbeCache(self.health,HEADERS).get(url))
        self.assertIsNone(ProbeCache(self.health).get(url))
        self.assertIsNone(ProbeCache(self.health,{'User-Agent':'Different'}).get(url))
        self.assertLessEqual(result['probe_bytes'],SAMPLE+TAIL)

    def test_lenovo_style_7z_is_checked_with_small_samples(self):
        result=SourceScheduler([self.base+'/tool.7z'],headers=HEADERS,health=self.health).next_source()
        self.assertEqual(result['probe_bytes'],SAMPLE+TAIL)
        self.assertGreater(result['size'],result['probe_bytes'])


if __name__=='__main__':unittest.main()
