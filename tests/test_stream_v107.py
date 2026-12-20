import io,tarfile,tempfile,unittest,tkinter as tk
from pathlib import Path
from unittest.mock import patch
from app import App
import extractor
from updates import Preferences
from test_extractor import transport

URL='https://fixture.invalid/vivo.zip'

def package(name,body):
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode='w:gz') as tar:
        for file,data in [('vendor_boot.img',bytes(9000000)),(name,body)]:
            item=tarfile.TarInfo('PD2309_A_14.0.23.8.W10.V000L1_vivo/'+file)
            item.size=len(data)
            tar.addfile(item,io.BytesIO(data))
    return buf.getvalue()


class StreamTests(unittest.TestCase):
    def test_tar_detection_confirmation_and_output(self):
        for partition in ('boot','init_boot'):
            image=b'ANDROID!'+bytes(8184)
            data=package(partition+'-verified.img',image)
            with tempfile.TemporaryDirectory() as folder,patch('extractor.urllib.request.urlopen',transport(data)):
                info=extractor.inspect_url(URL)
                self.assertEqual(info['model'],'PD2309')
                self.assertTrue(info['stream_tar'])
                self.assertFalse(info['partitions'][0]['confirmed'])
                self.assertTrue(extractor.extract(URL,folder)['stream_tar'])
                self.assertEqual(list(Path(folder).iterdir()),[])
                with self.assertRaises(ValueError):
                    extractor.extract(URL,folder,stream_size=len(data)+1)
                result=extractor.extract(URL,folder,partition=partition,organized=True,stream_size=len(data))
                self.assertEqual(Path(result['output']).read_bytes(),image)
                self.assertEqual(Path(result['output']).name,partition+'.img')
                with self.assertRaises(FileExistsError):
                    extractor.extract(URL,folder,partition=partition,organized=True,stream_size=len(data))

    def test_invalid_or_absent_image(self):
        for name,error in [('vendor_boot.img',extractor.PartitionUnavailable),('init_boot.img',ValueError)]:
            data=package(name,bytes(8192))
            with tempfile.TemporaryDirectory() as folder,patch('extractor.urllib.request.urlopen',transport(data)):
                with self.assertRaises(error):extractor.extract(URL,folder,stream_size=len(data))
                self.assertEqual(list(Path(folder).iterdir()),[])

    def test_shared_persistent_directory(self):
        with tempfile.TemporaryDirectory() as folder,patch('app_services.Preferences',side_effect=lambda:Preferences(Path(folder)/'prefs.json')):
            for i in range(2):
                root=tk.Tk();root.withdraw();app=App(root)
                try:
                    if not i:app.catalog_panel.output.set(folder)
                    self.assertEqual(app.output.get(),folder)
                    self.assertEqual(app.catalog_panel.output.get(),folder)
                finally:app.on_close()
