"""Install the pinned official Windows x64 portable engine, never at app startup."""
import hashlib
import io
import os
from pathlib import Path
import urllib.request
import zipfile

URL = 'https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-win-64bit-build1.zip'
# Microsoft winget-pkgs: manifests/a/aria2/aria2/1.37.0/aria2.aria2.installer.yaml
SHA256 = '67d015301eef0b612191212d564c5bb0a14b5b9c4796b76454276a4d28d9b288'
ROOT = Path(__file__).resolve().parent


def install():
    if os.name != 'nt':
        raise OSError('请用系统包管理器安装 aria2，并把 aria2c 放入 PATH')
    with urllib.request.urlopen(URL, timeout=60) as response:
        data = response.read(10*1024*1024+1)
    if len(data)>10*1024*1024 or hashlib.sha256(data).hexdigest()!=SHA256:
        raise ValueError('aria2 安装包校验失败，未安装')
    destination=ROOT/'tools'/'aria2'
    destination.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for filename in ('aria2c.exe','COPYING','README.html'):
            matches=[n for n in archive.namelist() if n.rsplit('/',1)[-1]==filename]
            if not matches:
                if filename=='aria2c.exe':raise ValueError('安装包缺少 aria2c.exe')
                continue
            content=archive.read(matches[0])
            path=destination/filename
            if path.exists():
                if path.read_bytes()==content:continue
                raise FileExistsError(f'保留已有文件，请先检查：{path}')
            temporary=path.with_suffix(path.suffix+'.part')
            with temporary.open('xb') as stream:stream.write(content)
            temporary.replace(path)
    print('aria2 已安装：'+str(destination/'aria2c.exe'))


if __name__=='__main__':install()
