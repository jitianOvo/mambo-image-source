import io
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import zstandard as zstd
import extractor
import zstd_codec
from direct_links import firmware_identity, report_url, access_error
from test_extractor import fixture, transport
from test_gui import Server, Handler


def vivo_fixture(part=b'init_boot'):
    data,image=fixture(kind=14,name=part)
    stream=io.BytesIO(data)
    with zipfile.ZipFile(stream,'a') as archive:
        archive.writestr('META-INF/com/android/metadata',
            'post-build=vivo/canoe/canoe:16/BUILD/release\nhardware-device=PD_TEST\npost-version=PD_TEST_A_16.0\npost-build-incremental=compiler123\n')
    return stream.getvalue(),image


class VivoTests(unittest.TestCase):
    def test_known_and_unknown_size_frames(self):
        for written in (True,False):
            data=zstd.ZstdCompressor(write_content_size=written).compress(b'hello')
            self.assertEqual(zstd_codec.decompress(data,5),b'hello')
            with self.assertRaises(ValueError):zstd_codec.decompress(data,4)

    def test_truncated_trailing_and_large_window_frames_rejected(self):
        data=zstd.ZstdCompressor().compress(b'hello')
        for damaged in (data[:-1],data+b'trailing',data+data,b'not zstd'):
            with self.assertRaises(ValueError):zstd_codec.decompress(damaged,10)
        with patch.object(zstd,'get_frame_parameters',return_value=SimpleNamespace(window_size=zstd_codec.MAX_WINDOW+1)):
            with self.assertRaisesRegex(ValueError,'window'):zstd_codec.decompress(data,10)

    def test_zstd_partition_hash_failure_writes_no_image(self):
        data,_=fixture(kind=14,bad_hash=True)
        with tempfile.TemporaryDirectory() as directory,patch('extractor.urllib.request.urlopen',transport(data)):
            with self.assertRaisesRegex(ValueError,'Partition SHA-256'):
                extractor.extract('https://fixture.invalid/test.zip',directory,notify=lambda *a,**k:None)
            self.assertFalse((Path(directory)/'init_boot.img').exists())

    def test_missing_codec_does_not_break_other_operations(self):
        data,_=fixture(kind=14)
        with patch('zstd_codec.backend',side_effect=ValueError('缺少 Zstandard 解码组件')):
            with patch('extractor.urllib.request.urlopen',transport(data)):
                info=extractor.inspect_url('https://fixture.invalid/test.zip',notify=lambda *a,**k:None)
            self.assertFalse(info['partitions'][0]['supported'])
            self.assertEqual(info['partitions'][0]['reason'],'需要安装解码组件')
            ordinary,_=fixture()
            with tempfile.TemporaryDirectory() as directory,patch('extractor.urllib.request.urlopen',transport(ordinary)):
                result=extractor.extract('https://fixture.invalid/test.zip',directory,notify=lambda *a,**k:None)
                self.assertTrue(result['payload_partition_hash_verified'])

    def test_real_metadata_hardware_model_and_post_version(self):
        rows=json.loads((Path(__file__).parent/'fixtures/vivo/metadata.json').read_text(encoding='utf-8'))
        for row,model in zip(rows,['PD2546MA','PD2547MA']):
            info=firmware_identity(row['metadata'])
            self.assertEqual(info['model'],model)
            self.assertEqual(info['brand'],'vivo / iQOO')
            self.assertTrue(info['version'].startswith(model[:-2]+'_A_'))
        self.assertEqual(firmware_identity('post-build=iQOO/model/device:16/build')['brand'],'iQOO')

    def test_temporary_download_token_hidden_and_expiry_explained(self):
        url='https://opusrom.top/dl/temporary-access-token/rom.zip'
        self.assertNotIn('temporary-access-token',report_url(url))
        for status in (401,403,404,410):self.assertIn('重新复制',access_error(url,status))

    def test_real_redirect_preserves_range_and_reuses_final_url(self):
        server=Server(('127.0.0.1',0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        try:
            for part in ('init_boot','boot'):
                Handler.calls.clear()
                with tempfile.TemporaryDirectory() as directory:
                    result=extractor.extract(base+f'/redirect-vivo-{part}.zip',directory,partition=part,notify=lambda *a,**k:None)
                    self.assertTrue(result['payload_partition_hash_verified'])
                    self.assertEqual((Path(directory)/(part+'.img')).read_bytes(),fixture(kind=14,name=part.encode())[1])
                self.assertEqual(sum(path.startswith('/redirect') for path,_ in Handler.calls),1)
                finals=[path for path,_ in Handler.calls if path.startswith('/vivo')]
                self.assertTrue(all(path.endswith('?token=unchanged%2Fvalue+data') for path in finals))
                self.assertTrue(all(header.startswith('bytes=') for _,header in Handler.calls))
        finally:
            server.shutdown();server.server_close();thread.join(timeout=3)


if __name__=='__main__':unittest.main()
