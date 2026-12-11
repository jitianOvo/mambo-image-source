import base64
import contextlib
import hashlib
import io
import json
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
import updates
import update_install
from app_info import REPOSITORY, EXE_ASSET
from output_layout import firmware_folder, component
from source_health import atomic_json
from test_extractor import fixture, transport
import extractor


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.key=Ed25519PrivateKey.generate()
        self.public=self.key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
        original=updates.verify_manifest
        self.verifier=patch.object(updates,'verify_manifest',lambda raw,sig,tag=None:original(raw,sig,tag,self.public))
        self.verifier.start()
        self.data=b'MZ'+b'new executable fixture'*1000
        self.raw,self.sig=self.signed()

    def tearDown(self):self.verifier.stop();self.temp.cleanup()

    def signed(self,**extra):
        value={'schema':1,'repository':REPOSITORY,'asset':EXE_ASSET,'version':'1.1.0','platform':'windows-x64',
               'size':len(self.data),'sha256':hashlib.sha256(self.data).hexdigest()}
        value.update(extra);raw=json.dumps(value).encode()
        return raw,base64.b64encode(self.key.sign(raw))

    def release(self):
        return {'tag':'v1.1.0','manifest_raw':self.raw,'signature':self.sig,
                'url':f'https://github.com/{REPOSITORY}/releases/download/v1.1.0/{EXE_ASSET}'}

    def fetch(self,missing=False,**extra):
        record={'tag_name':'v1.1.0','body':'变化：更快。','assets':[
            {'name':n,'browser_download_url':f'https://github.com/{REPOSITORY}/releases/download/v1.1.0/{n}'}
            for n in (EXE_ASSET,'update-manifest.json','update-manifest.sig')]}
        if missing:record['assets'].pop()
        record.update(extra)
        return lambda url,limit: self.raw if url.endswith('.json') else self.sig if url.endswith('.sig') else json.dumps(record).encode()

    def response(self,data=None,declared=None):
        class Response(io.BytesIO):pass
        r=Response(self.data if data is None else data)
        r.headers={'Content-Length':str(len(self.data) if declared is None else declared)}
        return lambda *a,**k:r

    def test_signed_manifest_and_tamper(self):
        self.assertEqual(updates.verify_manifest(self.raw,self.sig)['version'],'1.1.0')
        for raw,sig in ((self.raw+b' ',self.sig),(self.raw,b'invalid')):
            with self.assertRaises(ValueError):updates.verify_manifest(raw,sig)

    def test_signed_wrong_identity_rejected(self):
        for extra in ({'repository':'someone/else'},{'size':True},{'size':0},{'asset':'other.exe'},
                      {'version':'bad'},{'platform':'linux-x64'},{'sha256':'no'}):
            with self.subTest(extra=extra),self.assertRaises(ValueError):updates.verify_manifest(*self.signed(**extra))
        with self.assertRaises(ValueError):updates.verify_manifest(self.raw,self.sig,'v2.0.0')

    def test_check_skip_manual_and_changelog(self):
        self.assertEqual(updates.check_release(fetch=self.fetch(),skip='1.1.0')['status'],'skipped')
        result=updates.check_release(fetch=self.fetch(),skip='1.1.0',force=True)
        self.assertEqual(result['status'],'available');self.assertIn('更快',result['notes'])
        self.assertEqual(updates.check_release(fetch=self.fetch(),current='1.2.0')['status'],'current')

    def test_missing_prerelease_and_404(self):
        self.assertEqual(updates.check_release(fetch=self.fetch(missing=True))['status'],'preparing')
        self.assertEqual(updates.check_release(fetch=self.fetch(prerelease=True))['status'],'current')
        def absent(*a):raise urllib.error.HTTPError('https://fixture.invalid',404,'missing',{},None)
        self.assertEqual(updates.check_release(fetch=absent)['status'],'unpublished')

    def test_release_url_must_belong_to_repo(self):
        with self.assertRaises(ValueError):updates.release_url('https://example.com/update.exe','v1.1.0',EXE_ASSET)

    def test_download_valid_and_progress(self):
        events=[]
        job=updates.download_update(self.release(),lambda **e:events.append(e),root=self.root,opener=self.response())
        self.assertEqual((job/'new.exe').read_bytes(),self.data)
        self.assertEqual(events[-1]['received'],len(self.data))
        self.assertFalse((job/'new.exe.part').exists())

    def test_download_rejects_wrong_hash_size_excess_and_header(self):
        for data,declared in ((b'MZ'+bytes(len(self.data)-2),None),(self.data[:-1],None),
                              (self.data+b'x',None),(self.data,1)):
            with self.subTest(declared=declared,length=len(data)),self.assertRaises(ValueError):
                updates.download_update(self.release(),root=self.root,opener=self.response(data,declared))
            self.assertEqual(list(self.root.iterdir()),[])

    def test_cancel_removes_only_own_files(self):
        original=self.root/'keep.txt';original.write_text('keep')
        cancel=threading.Event();cancel.set()
        with self.assertRaises(updates.DownloadCancelled):
            updates.download_update(self.release(),cancel=cancel,root=self.root,opener=self.response())
        self.assertEqual([p.name for p in self.root.iterdir()],['keep.txt'])

    def install_job(self):
        job=self.root/('job-'+'a'*32);job.mkdir()
        (job/'manifest.json').write_bytes(self.raw);(job/'manifest.sig').write_bytes(self.sig)
        (job/'new.exe').write_bytes(self.data)
        target=self.root/'Mambo.exe';target.write_bytes(b'MZold')
        plan={'schema':1,'target':str(target),'nonce':'b'*64,'pid':1234,'old_sha256':updates.file_hash(target)}
        atomic_json(job/'plan.json',plan)
        return job,target

    def test_install_ack_cleans_old_only_after_healthy_start(self):
        job,target=self.install_job();keep=self.root/'outputs';keep.mkdir();(keep/'boot.img').write_bytes(b'keep')
        def launch(exe,plan=None):
            self.assertTrue(list(self.root.glob('*.rollback-*')))
            update_install.acknowledge(plan,target=exe,root=self.root,public_key=self.public,current='1.1.0')
            return type('Child',(),{'poll':lambda self:None})()
        self.assertTrue(update_install.apply_update(job/'plan.json',root=self.root,public_key=self.public,wait=lambda p:None,launch=launch))
        self.assertEqual(target.read_bytes(),self.data);self.assertEqual((keep/'boot.img').read_bytes(),b'keep')
        self.assertEqual(list(self.root.glob('*.rollback-*')),[])
        self.assertTrue(update_install.cleanup_installed(job/'plan.json',root=self.root));self.assertFalse(job.exists())

    def test_failed_new_launch_rolls_back(self):
        job,target=self.install_job();calls=[]
        def launch(exe,plan=None):
            calls.append(plan)
            return type('Child',(),{'poll':lambda self:1})()
        with self.assertRaises(OSError):
            update_install.apply_update(job/'plan.json',root=self.root,public_key=self.public,wait=lambda p:None,launch=launch)
        self.assertEqual(target.read_bytes(),b'MZold');self.assertEqual(calls[-1],None)
        self.assertEqual(json.loads((job/'result.json').read_text(encoding='utf-8'))['status'],'failed')

    def test_tamper_and_downgrade_leave_old_untouched(self):
        job,target=self.install_job()
        with self.assertRaises(ValueError):update_install.apply_update(job/'plan.json',root=self.root,public_key=self.public,current='2.0.0')
        (job/'new.exe').write_bytes(b'MZbad')
        with self.assertRaises(ValueError):update_install.apply_update(job/'plan.json',root=self.root,public_key=self.public)
        self.assertEqual(target.read_bytes(),b'MZold')

    def test_old_target_change_is_not_overwritten(self):
        job,target=self.install_job();target.write_bytes(b'MZuser edited')
        with self.assertRaises(ValueError):update_install.apply_update(job/'plan.json',root=self.root,public_key=self.public)
        self.assertEqual(target.read_bytes(),b'MZuser edited')

    def test_invalid_plan_and_job_rejected(self):
        job,target=self.install_job();plan=json.loads((job/'plan.json').read_text(encoding='utf-8'));plan['pid']=True
        atomic_json(job/'plan.json',plan)
        with self.assertRaises(ValueError):update_install.validate_job(job/'plan.json',self.root,self.public)
        with self.assertRaises(ValueError):updates.job_path(self.root/'unknown',self.root)

    def test_preferences_persist_and_corrupt_recovers(self):
        path=self.root/'preferences.json';prefs=updates.Preferences(path);prefs.set(welcome_hidden=True,skip_version='1.1.0')
        self.assertEqual(updates.Preferences(path).get('skip_version'),'1.1.0')
        path.write_text('{broken');self.assertEqual(updates.Preferences(path).data,{})


class OutputTests(unittest.TestCase):
    def test_one_level_same_firmware_same_folder(self):
        with tempfile.TemporaryDirectory() as d:
            folder=firmware_folder(d,'小米 15','OS4.0.6.0')
            self.assertEqual(folder.parent,Path(d).resolve());self.assertEqual(folder.name,'小米 15_OS4.0.6.0')
            self.assertEqual(folder,firmware_folder(d,'小米 15','OS4.0.6.0'))
            self.assertEqual(firmware_folder(d,'../../phone','../../v').parent,Path(d).resolve())
            self.assertEqual(component('CON','x'),'_CON')
            self.assertLessEqual(len(component('机'*100,'x')),65)

    def test_direct_extraction_uses_one_folder_and_preserves_image(self):
        archive,image=fixture()
        with tempfile.TemporaryDirectory() as d,patch.object(extractor.urllib.request,'urlopen',transport(archive)),contextlib.redirect_stdout(io.StringIO()):
            extractor.extract('https://fixture.invalid/rom.zip',d,organized=True)
            files=list(Path(d).glob('*/*.img'));self.assertEqual(len(files),1);self.assertEqual(files[0].read_bytes(),image)
            reports=list(Path(d).glob('*/*.extraction.json'));self.assertEqual(len(reports),1)
            self.assertEqual(json.loads(reports[0].read_text(encoding='utf-8'))['extracted_by']['author'],'jitian')
            with self.assertRaises(FileExistsError):extractor.extract('https://fixture.invalid/rom.zip',d,organized=True)


if __name__=='__main__':unittest.main()
