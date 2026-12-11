"""Signed GitHub Release metadata, bounded download, and persistent preferences."""
import base64
import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from app_info import VERSION, REPOSITORY, REPOSITORY_URL, EXE_ASSET
from release_trust import PUBLIC_KEY_HEX
from runtime_paths import DATA_DIR
from source_health import atomic_json
from release_notes import plain_notes

MAX_EXE=300*1048576
UPDATES_DIR=DATA_DIR/'updates'


def version_tuple(value):
    if not isinstance(value,str) or not re.fullmatch(r'v?\d{1,5}\.\d{1,5}\.\d{1,5}',value):
        raise ValueError('版本号格式不受支持')
    return tuple(map(int,value.removeprefix('v').split('.')))


def file_hash(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):digest.update(block)
    return digest.hexdigest()


class Preferences:
    def __init__(self,path=None):
        self.path=Path(path or DATA_DIR/'preferences.json')
        self.lock=threading.RLock()
        self.data={}
        try:
            if self.path.stat().st_size<=262144:
                value=json.loads(self.path.read_text(encoding='utf-8'))
                if isinstance(value,dict):self.data=value
        except (OSError,ValueError):pass

    def get(self,key,default=None):
        with self.lock:return self.data.get(key,default)

    def set(self,**values):
        with self.lock:
            self.data.update(values)
            atomic_json(self.path,self.data)


def release_url(url,tag,name,repository=REPOSITORY):
    expected=f'https://github.com/{repository}/releases/download/{tag}/{name}'
    if url!=expected:raise ValueError('更新文件不属于配置的发布仓库')
    return url


def read_url(url,limit):
    req=urllib.request.Request(url,headers={'User-Agent':'MamboImageSource/'+VERSION,
                                           'Accept':'application/vnd.github+json' if urlsplit(url).hostname=='api.github.com' else '*/*'})
    with urllib.request.urlopen(req,timeout=15) as response:
        data=response.read(limit+1)
        if len(data)>limit:raise ValueError('更新信息超过大小限制')
        return data


def verify_manifest(raw,signature,tag=None,public_key=PUBLIC_KEY_HEX):
    if len(raw)>65536 or len(signature)>1024:raise ValueError('更新签名格式异常')
    try:
        decoded=base64.b64decode(signature.strip(),validate=True)
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key)).verify(decoded,raw)
    except (ValueError,InvalidSignature) as exc:
        raise ValueError('发布签名校验失败，已停止更新') from exc
    value=json.loads(raw)
    if (not isinstance(value,dict) or value.get('schema')!=1 or value.get('repository')!=REPOSITORY
            or value.get('asset')!=EXE_ASSET or value.get('platform')!='windows-x64'
            or not isinstance(value.get('size'),int) or isinstance(value['size'],bool)
            or not 0<value['size']<=MAX_EXE or not re.fullmatch(r'[a-f0-9]{64}',str(value.get('sha256','')))):
        raise ValueError('更新清单与本程序不匹配')
    version_tuple(value.get('version'))
    if tag is not None and version_tuple(tag)!=version_tuple(value['version']):raise ValueError('版本与发布签名不一致')
    return value


def public_release(fetch):
    """Fallback to GitHub's public feed/assets; executable trust remains signature-based."""
    feed=ET.fromstring(fetch(REPOSITORY_URL+'/releases.atom',2*1048576))
    ns={'a':'http://www.w3.org/2005/Atom'}
    if not feed.findall('a:entry',ns):return None
    base=REPOSITORY_URL+'/releases/latest/download/'
    raw=fetch(base+'update-manifest.json',65536)
    sig=fetch(base+'update-manifest.sig',1024)
    manifest=verify_manifest(raw,sig)
    for entry in feed.findall('a:entry',ns):
        for link in entry.findall('a:link',ns):
            href=link.get('href','');prefix=REPOSITORY_URL+'/releases/tag/'
            if not href.startswith(prefix):continue
            tag=href[len(prefix):]
            try:matches=version_tuple(tag)==version_tuple(manifest['version'])
            except ValueError:continue
            if not matches:continue
            content=entry.find('a:content',ns)
            notes=plain_notes(content.text or '',html=content.get('type')=='html') if content is not None else ''
            return {'tag_name':tag,'body':notes,'assets':[
                {'name':name,'browser_download_url':REPOSITORY_URL+'/releases/download/'+tag+'/'+name}
                for name in (EXE_ASSET,'update-manifest.json','update-manifest.sig')]},raw,sig
    raise ValueError('发布目录与签名版本尚未同步，请稍后检查')


def check_release(current=VERSION,skip=None,force=False,fetch=read_url):
    signed=None
    try:raw=fetch(f'https://api.github.com/repos/{REPOSITORY}/releases/latest',2*1048576)
    except urllib.error.HTTPError as exc:
        status=exc.code
        limited=status==429 or exc.headers.get('X-RateLimit-Remaining')=='0' or bool(exc.headers.get('Retry-After'))
        exc.close()
        if status==404:return {'status':'unpublished','message':'未找到公开仓库或正式 Release，暂时无法在线更新。'}
        if status not in (403,429):raise
        try:
            fallback=public_release(fetch)
            if fallback is None:return {'status':'unpublished','message':'公开发布页暂时没有版本。'}
            release,*signed=fallback
        except urllib.error.HTTPError as fallback_error:
            code=fallback_error.code;fallback_error.close()
            if code==404:return {'status':'unpublished','message':'GitHub API 暂不可用，公开发布源也未找到仓库或完整 Release。请先完成正式发布。'}
            return {'status':'rate_limited' if limited else 'unavailable','message':
                    ('当前网络的 GitHub 查询额度已用完' if limited else 'GitHub 拒绝了更新查询（HTTP '+str(status)+'）')+'，备用发布源暂不可用。稍后重试，或打开发布页查看。'}
        except (OSError,ET.ParseError):
            return {'status':'unavailable','message':'GitHub 更新查询和备用发布源暂时不可用，请稍后重试。'}
    else:release=json.loads(raw)
    if not isinstance(release,dict) or release.get('draft') or release.get('prerelease'):
        return {'status':'current','message':'暂无新的正式版本'}
    tag=release.get('tag_name','')
    if version_tuple(tag)<=version_tuple(current):return {'status':'current','message':'已是最新正式版'}
    try:skipped=version_tuple(skip) if skip else None
    except ValueError:skipped=None
    if not force and skipped and version_tuple(tag)==skipped:return {'status':'skipped','message':'已跳过此版本'}
    assets=release.get('assets',[])
    if not isinstance(assets,list):raise ValueError('Release 附件格式异常')
    wanted={}
    for name in (EXE_ASSET,'update-manifest.json','update-manifest.sig'):
        matches=[a for a in assets if isinstance(a,dict) and a.get('name')==name and a.get('state','uploaded')=='uploaded']
        if len(matches)!=1:return {'status':'preparing','message':'新版本已发布，安装文件尚未准备完成'}
        wanted[name]=release_url(matches[0].get('browser_download_url'),tag,name)
    manifest_raw,signature=signed if signed else (fetch(wanted['update-manifest.json'],65536),fetch(wanted['update-manifest.sig'],1024))
    manifest=verify_manifest(manifest_raw,signature,tag)
    notes=release.get('body') or '此版本没有填写更新说明。'
    if not isinstance(notes,str):raise ValueError('更新日志格式异常')
    return {'status':'available','tag':tag,'version':manifest['version'],'manifest':manifest,
            'manifest_raw':manifest_raw,'signature':signature,'url':wanted[EXE_ASSET],
            'notes':plain_notes(notes),'page':REPOSITORY_URL+'/releases/tag/'+tag}


class DownloadCancelled(Exception):pass


def job_path(path,root=None):
    root=Path(root or UPDATES_DIR).resolve()
    path=Path(path)
    if path.is_symlink() or path.resolve().parent!=root or not re.fullmatch(r'job-[a-f0-9]{32}',path.name):
        raise ValueError('无效的更新临时目录')
    return path.resolve()


def download_update(release,notify=lambda **k:None,cancel=None,root=None,opener=urllib.request.urlopen):
    manifest=verify_manifest(release['manifest_raw'],release['signature'],release['tag'])
    url=release_url(release['url'],release['tag'],EXE_ASSET)
    root=Path(root or UPDATES_DIR);root.mkdir(parents=True,exist_ok=True)
    if shutil.disk_usage(root).free<manifest['size']*3+32*1048576:raise OSError('更新临时空间不足')
    job=root/('job-'+uuid.uuid4().hex);job.mkdir()
    try:
        (job/'manifest.json').write_bytes(release['manifest_raw'])
        (job/'manifest.sig').write_bytes(release['signature'])
        digest=hashlib.sha256();received=0;started=time.monotonic()
        request=urllib.request.Request(url,headers={'User-Agent':'MamboImageSource/'+VERSION,'Accept-Encoding':'identity'})
        with opener(request,timeout=20) as response, (job/'new.exe.part').open('xb') as stream:
            declared=response.headers.get('Content-Length')
            if declared and int(declared)!=manifest['size']:raise ValueError('更新文件大小与签名清单不符')
            while True:
                if cancel and cancel.is_set():raise DownloadCancelled('已取消更新下载')
                chunk=response.read(min(262144,manifest['size']-received+1))
                if not chunk:break
                received+=len(chunk)
                if received>manifest['size']:raise ValueError('更新文件超过签名清单大小')
                stream.write(chunk);digest.update(chunk)
                notify(received=received,total=manifest['size'],speed=received/max(.01,time.monotonic()-started))
        if cancel and cancel.is_set():raise DownloadCancelled('已取消更新下载')
        if received!=manifest['size'] or digest.hexdigest()!=manifest['sha256']:raise ValueError('更新文件校验失败，未替换当前版本')
        with (job/'new.exe.part').open('rb') as stream:
            if stream.read(2)!=b'MZ':raise ValueError('更新文件不是 Windows 程序')
        (job/'new.exe.part').rename(job/'new.exe')
        return job
    except Exception:
        for name in ('manifest.json','manifest.sig','new.exe.part'):
            (job/name).unlink(missing_ok=True)
        job.rmdir()
        raise
