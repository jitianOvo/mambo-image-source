"""A separate copy of the running one-file app installs verified updates."""
import ctypes
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from app_info import VERSION
from release_trust import PUBLIC_KEY_HEX
from runtime_paths import independent_environment
from source_health import atomic_json
from updates import UPDATES_DIR, job_path, verify_manifest, file_hash, version_tuple


def validate_job(plan_path,root=None,public_key=PUBLIC_KEY_HEX):
    path=Path(plan_path)
    if path.is_symlink():raise ValueError('更新计划不能是链接')
    path=path.resolve()
    job=job_path(path.parent,root)
    if path.name!='plan.json' or path.stat().st_size>65536:raise ValueError('无效的更新计划')
    plan=json.loads(path.read_text(encoding='utf-8'))
    for name,limit in (('manifest.json',65536),('manifest.sig',1024)):
        item=job/name
        if item.is_symlink() or item.stat().st_size>limit:raise ValueError('更新清单格式异常')
    manifest=verify_manifest((job/'manifest.json').read_bytes(),(job/'manifest.sig').read_bytes(),public_key=public_key)
    target=Path(plan['target'])
    if (not target.is_absolute() or target.is_symlink() or target.suffix.lower()!='.exe'
            or target.parent.resolve()==job or plan.get('schema')!=1
            or not re.fullmatch(r'[a-f0-9]{64}',str(plan.get('nonce','')))
            or not re.fullmatch(r'[a-f0-9]{64}',str(plan.get('old_sha256','')))
            or type(plan.get('pid')) is not int or plan['pid']<=0):
        raise ValueError('更新目标无效')
    staged=job/'new.exe'
    if staged.is_symlink() or not staged.is_file() or staged.stat().st_size!=manifest['size'] or file_hash(staged)!=manifest['sha256']:
        raise ValueError('更新文件校验失败')
    return job,plan,manifest,target.resolve()


def prepare_install(job,target=None,pid=None):
    job=job_path(job)
    target=Path(target or sys.executable).resolve()
    manifest=verify_manifest((job/'manifest.json').read_bytes(),(job/'manifest.sig').read_bytes())
    if version_tuple(manifest['version'])<=version_tuple(VERSION):raise ValueError('不安装相同或更旧的版本')
    helper=job/'helper.exe'
    if helper.exists():
        if helper.is_symlink() or file_hash(helper)!=file_hash(target):raise ValueError('更新助手与当前程序不一致')
    else:
        with target.open('rb') as source,helper.open('xb') as output:shutil.copyfileobj(source,output,1048576)
    plan={'schema':1,'target':str(target),'old_sha256':file_hash(target),'nonce':secrets.token_hex(32),'pid':pid or os.getpid()}
    atomic_json(job/'plan.json',plan)
    validate_job(job/'plan.json')
    return job/'plan.json'


def launch_helper(plan):
    return subprocess.Popen([str(Path(plan).parent/'helper.exe'),'--apply-update',str(plan)],
                            cwd=Path(plan).parent,env=independent_environment(),
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)


def wait_process(pid,timeout=45):
    if os.name=='nt':
        kernel=ctypes.windll.kernel32
        kernel.OpenProcess.argtypes=[ctypes.c_ulong,ctypes.c_int,ctypes.c_ulong]
        kernel.OpenProcess.restype=ctypes.c_void_p
        handle=kernel.OpenProcess(0x100000,False,pid)
        if not handle:return
        try:
            kernel.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_ulong]
            if kernel.WaitForSingleObject(handle,int(timeout*1000))!=0:raise TimeoutError('旧版尚未退出，请关闭后重试')
        finally:
            kernel.CloseHandle.argtypes=[ctypes.c_void_p];kernel.CloseHandle(handle)
    else:
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            try:os.kill(pid,0)
            except ProcessLookupError:return
            time.sleep(.2)
        raise TimeoutError('旧版尚未退出')


def replace_wait(source,target,timeout=20):
    end=time.monotonic()+timeout
    while True:
        try:os.replace(source,target);return
        except PermissionError:
            if time.monotonic()>=end:raise
            time.sleep(.25)


def launch_app(target,plan=None):
    args=[str(target)]+(['--updated-from',str(plan)] if plan else [])
    return subprocess.Popen(args,cwd=target.parent,env=independent_environment(),
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)


def apply_update(plan_path,root=None,public_key=PUBLIC_KEY_HEX,current=VERSION,
                 wait=wait_process,launch=launch_app,health_timeout=60):
    job,plan,manifest,target=validate_job(plan_path,root,public_key)
    if version_tuple(manifest['version'])<=version_tuple(current):raise ValueError('拒绝降级或重复安装')
    if not target.is_file() or file_hash(target)!=plan.get('old_sha256'):raise ValueError('当前程序已变化，未执行替换')
    backup=target.with_name('.'+target.name+'.rollback-'+job.name)
    incoming=target.with_name('.'+target.name+'.incoming-'+job.name)
    if backup.exists() or incoming.exists():raise FileExistsError('已有更新恢复文件，请先检查')
    if shutil.disk_usage(target.parent).free<manifest['size']+16*1048576:raise OSError('程序所在磁盘空间不足')
    moved=False;installed=False;child=None
    try:
        with (job/'new.exe').open('rb') as source,incoming.open('xb') as output:
            shutil.copyfileobj(source,output,1048576)
        if file_hash(incoming)!=manifest['sha256']:raise ValueError('更新副本校验失败')
        wait(plan['pid'])
        if file_hash(target)!=plan['old_sha256']:raise ValueError('等待期间当前程序已变化')
        replace_wait(target,backup);moved=True
        replace_wait(incoming,target);installed=True
        (job/'ack.json').unlink(missing_ok=True)
        child=launch(target,job/'plan.json')
        end=time.monotonic()+health_timeout
        while time.monotonic()<end:
            if (job/'ack.json').exists():
                try:ack=json.loads((job/'ack.json').read_text(encoding='utf-8'))
                except (OSError,ValueError):ack={}
                if (ack.get('nonce')==plan['nonce'] and ack.get('version')==manifest['version']
                        and ack.get('sha256')==manifest['sha256'] and file_hash(target)==manifest['sha256']):
                    if file_hash(backup)!=plan['old_sha256']:raise ValueError('旧版恢复文件发生变化')
                    backup.unlink()
                    atomic_json(job/'result.json',{'status':'installed','version':manifest['version']})
                    return True
            if child.poll() is not None:break
            time.sleep(.2)
        raise OSError('新版未完成启动确认，正在恢复旧版')
    except Exception as exc:
        if moved:
            if child and child.poll() is None:
                from aria_engine import stop_process
                stop_process(child)
                try:child.wait(timeout=5)
                except subprocess.TimeoutExpired:child.kill();child.wait(timeout=5)
            if backup.exists() and file_hash(backup)==plan['old_sha256']:
                if not target.exists() or (installed and file_hash(target)==manifest['sha256']):
                    replace_wait(backup,target)
                    launch(target)
        atomic_json(job/'result.json',{'status':'failed','message':str(exc)[:1000]})
        raise
    finally:
        if incoming.exists() and file_hash(incoming)==manifest['sha256']:incoming.unlink()


def acknowledge(plan_path,target=None,root=None,public_key=PUBLIC_KEY_HEX,current=VERSION):
    job,plan,manifest,expected=validate_job(plan_path,root,public_key)
    target=Path(target or sys.executable).resolve()
    if target!=expected or manifest['version']!=current or file_hash(target)!=manifest['sha256']:
        raise ValueError('新版启动身份校验失败')
    atomic_json(job/'ack.json',{'nonce':plan['nonce'],'version':current,'sha256':manifest['sha256']})


def cleanup_installed(plan_path,root=None):
    job=job_path(Path(plan_path).parent,root)
    try:result=json.loads((job/'result.json').read_text(encoding='utf-8'))
    except (OSError,ValueError):return False
    if result.get('status')!='installed':return False
    # Exact allowlist, never recursively delete the installation or its outputs.
    names=('helper.exe','new.exe','manifest.json','manifest.sig','plan.json','ack.json','result.json')
    for name in names:
        path=job/name
        if path.is_symlink():raise ValueError('更新临时文件出现链接，停止清理')
    for name in names:(job/name).unlink(missing_ok=True)
    job.rmdir()
    return True
