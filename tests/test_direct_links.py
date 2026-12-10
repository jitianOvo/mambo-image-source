import io
import json
import tempfile
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest.mock import patch

import extractor
from direct_links import normalize_url, report_url, access_error, firmware_identity
from test_extractor import fixture, transport

SIGNED = 'https://gauss-compota-c-cn.allawnfs.com/component-ota/test.zip?sign=abc&t=1&AWSAccessKeyId=key&Expires=1999999999&Signature=%2FaB%2Fc+d%3D'


def branded_fixture(brand='OnePlus', model='PYB110', part=b'init_boot'):
    archive, image = fixture(name=part)
    stream = io.BytesIO(archive)
    with zipfile.ZipFile(stream, 'a') as zipped:
        zipped.writestr('META-INF/com/android/metadata',
                        f'post-build={brand}/{model}/device:17/BUILD/key:user/release-keys\nproduct_name={model}\nversion_name={model}_17.0.2.301(CN01)\n')
    return stream.getvalue(), image


class DirectLinkTests(unittest.TestCase):
    def test_signed_query_is_preserved_byte_for_byte(self):
        for text in (SIGNED, '  '+SIGNED+'  ', '<'+SIGNED+'>', '[固件]('+SIGNED.replace('&','\\&')+')', SIGNED.replace('&','&amp;')):
            self.assertEqual(normalize_url(text), SIGNED)
        self.assertIn('%2FaB%2Fc+d%3D', normalize_url(SIGNED))

    def test_invalid_or_multiple_urls_rejected(self):
        for text in ('file:///rom.zip', 'https://user:secret@host/file.zip', SIGNED+' '+SIGNED,
                     '[a]('+SIGNED+') [b]('+SIGNED+')', SIGNED+'\nextra', SIGNED+'#fragment'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                normalize_url(text)

    def test_signature_is_not_written_to_report(self):
        redacted = report_url(SIGNED)
        for value in ('AWSAccessKeyId', 'Signature=', '%2FaB', 'sign=abc'):
            self.assertNotIn(value, redacted)
        self.assertEqual(report_url('https://host/test.zip'), 'https://host/test.zip')

    def test_expired_and_invalid_signature_errors(self):
        with patch('direct_links.time.time', return_value=2000000000):
            self.assertIn('已过期', access_error(SIGNED,403))
        with patch('direct_links.time.time', return_value=1000000000):
            self.assertIn('重新获取完整直链', access_error(SIGNED,403))
        self.assertIsNone(access_error(SIGNED,500))

    def test_expired_403_not_retried(self):
        error = urllib.error.HTTPError(SIGNED,403,'Forbidden',{},None)
        with patch('extractor.urllib.request.urlopen', side_effect=error) as opened, patch('direct_links.time.time', return_value=2000000000):
            with self.assertRaisesRegex(ValueError,'已过期'):
                extractor.inspect_url(SIGNED,notify=lambda *a,**k:None)
        self.assertEqual(opened.call_count,1)

    def test_local_expiry_does_not_override_working_server(self):
        archive,_ = branded_fixture()
        with patch('extractor.urllib.request.urlopen', transport(archive)), patch('direct_links.time.time', return_value=2000000000):
            result = extractor.inspect_url(SIGNED,notify=lambda *a,**k:None)
        self.assertEqual(result['brand'],'一加')

    def test_all_three_brands_parse_and_extract_signed_links(self):
        for brand,model,label in [('OnePlus','PYB110','一加'),('OPPO','PMX110','OPPO'),('realme','RMX_TEST','真我')]:
            for part in ('boot','init_boot'):
                with self.subTest(brand=brand,part=part), tempfile.TemporaryDirectory() as directory:
                    archive,image = branded_fixture(brand,model,part.encode())
                    seen=[]; original=transport(archive)
                    def open_url(request,timeout):
                        seen.append(request.full_url)
                        return original(request,timeout)
                    with patch('extractor.urllib.request.urlopen',open_url):
                        info = extractor.inspect_url('[固件]('+SIGNED.replace('&','\\&')+')',notify=lambda *a,**k:None)
                        self.assertEqual((info['brand'],info['model']),(label,model))
                        self.assertEqual(info['partitions'],[{'name':part,'size':8192,'supported':True}])
                        self.assertEqual(list(Path(directory).iterdir()),[])
                        self.assertLess(info['downloaded'],len(archive)//2)
                        result=extractor.extract(SIGNED,directory,partition=part,notify=lambda *a,**k:None)
                    self.assertTrue(all(url==SIGNED for url in seen))
                    self.assertEqual((Path(directory)/(part+'.img')).read_bytes(),image)
                    self.assertNotIn('Signature=',json.dumps(result))

    def test_unknown_brand_not_guessed_from_shared_host(self):
        self.assertEqual(firmware_identity('product_name=UNKNOWN')['brand'],'未知品牌')

    def test_saved_real_metadata_identifies_supplied_packages(self):
        records=json.loads((Path(__file__).parent/'fixtures/allawn/metadata.json').read_text(encoding='utf-8'))
        for record,brand,model in zip(records,['一加','OPPO'],['PYB110','PMX110']):
            info=firmware_identity(record['ota_metadata'])
            self.assertEqual((info['brand'],info['model']),(brand,model))
            manifest=(Path(__file__).parent/'fixtures/allawn'/(record['filename']+'.manifest')).read_bytes()
            parts=[extractor.fields(raw) for raw in extractor.fields(manifest)[13]]
            self.assertTrue({'boot','init_boot'} <= {extractor.one(p,1).decode() for p in parts})

    def test_no_payload_reports_unsupported(self):
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w') as z:z.writestr('other.bin',bytes(200000))
        with patch('extractor.urllib.request.urlopen',transport(stream.getvalue())):
            with self.assertRaisesRegex(ValueError,'不含 payload.bin'):
                extractor.inspect_url(SIGNED,notify=lambda *a,**k:None)

    def test_delta_partition_not_offered_as_supported(self):
        archive,_=fixture(kind=4)
        with patch('extractor.urllib.request.urlopen',transport(archive)):
            info=extractor.inspect_url(SIGNED,notify=lambda *a,**k:None)
        self.assertFalse(info['partitions'][0]['supported'])


if __name__ == '__main__':unittest.main()
