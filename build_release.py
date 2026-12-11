"""Build one Windows executable and sign its immutable update manifest."""
import base64
import json
import importlib.metadata
import os
import shutil
import subprocess
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from app_info import VERSION,NAME,AUTHOR,QQ,REPOSITORY,EXE_ASSET
from release_trust import PUBLIC_KEY_HEX
from updates import file_hash

ROOT=Path(__file__).resolve().parent


def signing_key():
    encoded=os.environ.get('MAMBO_RELEASE_SIGNING_KEY_B64')
    if encoded:raw=base64.b64decode(encoded,validate=True)
    else:
        path=Path(os.environ.get('MAMBO_SIGNING_KEY_FILE') or ROOT/'.git/lifecycle-manager/release-signing/jitian-release-key.pem')
        raw=path.read_bytes()
    key=serialization.load_pem_private_key(raw,password=None)
    if not isinstance(key,Ed25519PrivateKey):raise ValueError('发布密钥类型错误')
    public=key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw).hex()
    if public!=PUBLIC_KEY_HEX:raise ValueError('发布密钥与程序内置公钥不匹配')
    return key


def main():
    if os.name!='nt':raise OSError('Windows 单文件版须在 Windows 上构建')
    key=signing_key()  # Fail before build/publish if the official signer is unavailable.
    aria=ROOT/'tools/aria2/aria2c.exe'
    if not aria.exists():
        from setup_aria2 import install
        install()
    release=ROOT/'release'/('v'+VERSION);release.mkdir(parents=True,exist_ok=True)
    work=ROOT/'build'/VERSION;work.mkdir(parents=True,exist_ok=True)
    exe=release/EXE_ASSET
    if exe.exists():
        backup=ROOT/'build/previous'/(VERSION+'-'+file_hash(exe)[:12])
        backup.mkdir(parents=True,exist_ok=True)
        for name in (EXE_ASSET,'update-manifest.json','update-manifest.sig','SHA256SUMS.txt'):
            path=release/name
            if path.exists() and not (backup/name).exists():shutil.copy2(path,backup/name)
    numbers=tuple(map(int,VERSION.split('.')))+(0,)
    version_file=work/'version-info.txt'
    strings={'CompanyName':AUTHOR,'FileDescription':NAME,'FileVersion':VERSION,
             'InternalName':'MamboImageSource','OriginalFilename':EXE_ASSET,
             'ProductName':NAME,'ProductVersion':VERSION,'LegalCopyright':f'Copyright (C) 2026 {AUTHOR}; QQ: {QQ}'}
    version_file.write_text('VSVersionInfo(ffi=FixedFileInfo(filevers='+repr(numbers)+',prodvers='+repr(numbers)+
        ',mask=0x3f,flags=0x0,OS=0x40004,fileType=0x1,subtype=0x0,date=(0,0)),kids=[StringFileInfo([StringTable("080404b0",['+
        ','.join('StringStruct('+repr(k)+','+repr(v)+')' for k,v in strings.items())+
        '])]),VarFileInfo([VarStruct("Translation",[2052,1200])])])',encoding='utf-8')
    licenses=work/'third-party-licenses';licenses.mkdir(exist_ok=True)
    for package in ('cryptography','cffi','zstandard','sv-ttk','pyinstaller'):
        distribution=importlib.metadata.distribution(package)
        for entry in distribution.files or []:
            if any(word in entry.name.lower() for word in ('license','copying')) and entry.suffix.lower() not in ('.py','.pyc'):
                source=Path(distribution.locate_file(entry))
                if source.is_file():
                    folder=licenses/package;folder.mkdir(exist_ok=True)
                    shutil.copy2(source,folder/entry.name)
    python_license=Path(sys.base_prefix)/'LICENSE.txt'
    if python_license.exists():shutil.copy2(python_license,licenses/'Python-LICENSE.txt')
    cmd=[sys.executable,'-m','PyInstaller','--noconfirm','--clean','--onefile','--windowed',
         '--name','MamboImageSource','--icon',str(ROOT/'assets/icon.ico'),'--version-file',str(version_file),
         '--distpath',str(release),'--workpath',str(work/'pyinstaller'),'--specpath',str(work),
         '--collect-all','sv_ttk','--collect-all','zstandard',
         '--add-data',str(ROOT/'assets')+';assets',
         '--add-data',str(ROOT/'docs/CHANGELOG.md')+';docs',
         '--add-data',str(ROOT/'LICENSE')+';.',
         '--add-data',str(ROOT/'THIRD_PARTY_NOTICES.md')+';.',
         '--add-data',str(licenses)+';third-party-licenses',
         '--add-binary',str(aria)+';tools/aria2',
         '--add-data',str(ROOT/'tools/aria2/COPYING')+';tools/aria2',str(ROOT/'entry.py')]
    subprocess.run(cmd,cwd=ROOT,check=True)
    manifest={'schema':1,'repository':REPOSITORY,'version':VERSION,'platform':'windows-x64',
              'asset':EXE_ASSET,'size':exe.stat().st_size,'sha256':file_hash(exe),'author':AUTHOR}
    raw=json.dumps(manifest,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
    (release/'update-manifest.json').write_bytes(raw)
    (release/'update-manifest.sig').write_bytes(base64.b64encode(key.sign(raw))+b'\n')
    (release/'SHA256SUMS.txt').write_text(manifest['sha256']+'  '+EXE_ASSET+'\n',encoding='ascii')
    print('Release ready: '+str(release))


if __name__=='__main__':main()
