"""aria2 drives a bounded virtual file containing ONLY selected partition blobs.

The loopback bridge translates its parallel ranges into validated OTA ranges.
Neither the full ROM URL nor download credentials are exposed to aria2/RPC.
"""
import bisect
import http.server
import http.client
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from downloader import request, range_response, NETWORK_ERRORS

ROOT=Path(__file__).resolve().parent
from runtime_paths import CACHE_DIR
TEMP_ROOT=CACHE_DIR/'aria2'
CHUNK=1024*1024


def engine_path():
    if os.environ.get('MAMBO_ARIA2')=='disabled':return None
    explicit=os.environ.get('MAMBO_ARIA2')
    if explicit:
        path=Path(explicit).expanduser()
        if not path.is_file():raise OSError('指定的 aria2c 不存在')
        return str(path.resolve())
    local=ROOT/'tools'/'aria2'/('aria2c.exe' if os.name=='nt' else 'aria2c')
    return str(local) if local.is_file() else shutil.which('aria2c')


def stop_process(process):
    """Stop only this app's owned worker and descendants, including aria2."""
    if process is None or process.poll() is not None:return
    if os.name=='nt':
        subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],
                       stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW,timeout=5,check=False)
    if process.poll() is None:process.terminate()


def cleanup_job(directory):
    path=Path(directory)
    if (path.is_symlink() or path.resolve().parent!=TEMP_ROOT.resolve()
            or not re.fullmatch(r'job-[a-zA-Z0-9_-]+',path.name)):
        raise ValueError('无效的临时下载目录')
    if path.exists():shutil.rmtree(path)


class Bridge:
    def __init__(self, remote, spans):
        self.remote=remote
        self.spans=[]
        self.ends=[]
        total=0
        for offset,length in spans:
            self.spans.append((total,offset,length))
            total+=length
            self.ends.append(total)
        self.size=total
        self.lock=threading.RLock()
        self.route_lock=threading.Lock()
        self.reserved=0
        self.active=0
        self.completed=[]
        self.error=None
        self.cancel=threading.Event()
        self.token='/'+secrets.token_urlsafe(32)+'/partition.bin'
        scheduler=getattr(remote,'scheduler',None)
        self.scheduler=scheduler
        healthy=[s for s in getattr(remote,'sources',[]) if s['url'] not in getattr(remote,'failed',set())]
        self.source=(healthy[0].copy() if healthy else
                     {'url':remote.request_url,'size':remote.size,'etag':remote.etag})
        self.headers=scheduler.headers if scheduler else {'User-Agent':'Mozilla/5.0'}

    def mark(self,start,end):
        with self.lock:
            merged=[]
            for a,b in sorted(self.completed+[(start,end)]):
                if merged and a<=merged[-1][1]:merged[-1]=(merged[-1][0],max(b,merged[-1][1]))
                else:merged.append((a,b))
            self.completed=merged

    def snapshot(self):
        with self.lock:
            return sum(b-a for a,b in self.completed),self.remote.total,self.active

    def upstream(self,start,length):
        for attempt in range(2):
            if self.cancel.is_set():raise OSError('下载已停止')
            with self.lock:
                if self.remote.total+self.reserved+length>self.remote.budget:
                    raise ValueError('本次读取已达到流量上限')
                self.reserved+=length
            remaining=length
            source=self.source.copy()
            try:
                with request(source['url'],start,start+length-1,source.get('etag'),self.headers) as response:
                    _,count=range_response(response,start,start+length-1,self.remote.size)
                    if count!=length or (source.get('etag') and response.headers.get('ETag')!=source['etag']):
                        raise ValueError('固件文件已变化，请重新获取链接')
                    chunks=[]
                    while remaining:
                        if self.cancel.is_set():raise OSError('下载已停止')
                        try:chunk=response.read(min(65536,remaining))
                        except http.client.IncompleteRead as exc:
                            with self.lock:
                                self.remote.total+=len(exc.partial)
                                self.reserved-=len(exc.partial)
                            remaining-=len(exc.partial)
                            raise
                        if not chunk:raise OSError('分段响应提前结束')
                        with self.lock:
                            self.remote.total+=len(chunk)
                            self.reserved-=len(chunk)
                        remaining-=len(chunk)
                        chunks.append(chunk)
                    with self.lock:
                        self.remote.ranges.append({'offset':start,'length':length})
                    return b''.join(chunks)
            except NETWORK_ERRORS:
                if attempt or not self.scheduler:raise
                with self.route_lock:
                    if self.source['url']==source['url']:
                        self.scheduler.fail(source['url'],OSError('分段读取失败'))
                        self.source=self.scheduler.next_source(self.remote.sources[0])
            finally:
                with self.lock:self.reserved-=remaining

    def serve(self, handler, head=False):
        if handler.path!=self.token:
            handler.send_error(404);return
        header=handler.headers.get('Range')
        start,end=0,self.size-1
        if header:
            match=re.fullmatch(r'bytes=(\d+)-(\d*)',header)
            if not match:
                handler.send_error(416);return
            start=int(match[1]);end=int(match[2]) if match[2] else end
        if not 0<=start<=end<self.size:
            handler.send_error(416);return
        handler.send_response(206 if header else 200)
        handler.send_header('Content-Length',str(end-start+1))
        handler.send_header('Accept-Ranges','bytes')
        handler.send_header('Content-Type','application/octet-stream')
        handler.send_header('Connection','close')
        if header:handler.send_header('Content-Range',f'bytes {start}-{end}/{self.size}')
        handler.end_headers()
        if head:return
        with self.lock:self.active+=1
        try:
            cursor=start
            while cursor<=end:
                i=bisect.bisect_right(self.ends,cursor)
                virtual,offset,length=self.spans[i]
                count=min(CHUNK,end-cursor+1,virtual+length-cursor)
                data=self.upstream(offset+cursor-virtual,count)
                handler.wfile.write(data)
                self.mark(cursor,cursor+count)
                cursor+=count
        except (BrokenPipeError,ConnectionResetError):
            pass  # aria2 may redistribute an in-flight segment.
        except Exception as exc:
            with self.lock:self.error=exc
        finally:
            with self.lock:self.active-=1
            handler.close_connection=True


def download(remote,spans,directory,executable):
    bridge=Bridge(remote,spans)
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def do_GET(self):bridge.serve(self)
        def do_HEAD(self):bridge.serve(self,head=True)
    server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    server.daemon_threads=True
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    file=Path(directory)/'partition.bin'
    cmd=[executable,'--no-conf=true','--enable-rpc=false','--split=4','--max-connection-per-server=4',
         '--min-split-size=1M','--file-allocation=none','--allow-overwrite=false','--auto-file-renaming=false',
         '--continue=false','--max-tries=2','--retry-wait=1','--connect-timeout=5','--timeout=30',
         '--summary-interval=0','--console-log-level=error','--download-result=hide',
         '--check-certificate=true','--all-proxy=','--http-proxy=','--https-proxy=',
         '--enable-color=false','--stop-with-process='+str(os.getpid()),
         '--dir='+str(directory),'--out=partition.bin',
         f'http://127.0.0.1:{server.server_port}'+bridge.token]
    process=None
    previous=remote.total;last=time.monotonic();speed=0
    started=last
    try:
        process=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                 creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        while True:
            code=process.poll()
            now=time.monotonic()
            completed,received,active=bridge.snapshot()
            instant=(received-previous)/max(.001,now-last)
            speed=instant if not speed else .4*instant+.6*speed
            remote.notify('download',engine='aria2',completed=completed,total=bridge.size,
                          downloaded=received,speed=speed,eta=(bridge.size-completed)/speed if speed>0 else None,
                          connections=active,value=90*completed/bridge.size)
            if code is not None:break
            if now-started>3600:
                raise TimeoutError('下载超过一小时，请检查线路后重试')
            previous,last=received,now
            time.sleep(.25)
        if code!=0:
            if bridge.error:raise OSError('分区下载中断：'+str(bridge.error)) from None
            raise OSError(f'aria2 下载未完成（退出码 {code}）')
        if not file.is_file() or file.stat().st_size!=bridge.size:
            raise ValueError('aria2 下载数据长度不一致')
        return file
    finally:
        bridge.cancel.set()
        if process and process.poll() is None:
            process.terminate()
            try:process.wait(timeout=3)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        server.shutdown();server.server_close();thread.join(timeout=2)
        # Freeze byte accounting before producing the extraction report.
        deadline=time.monotonic()+14
        while bridge.snapshot()[2] and time.monotonic()<deadline:time.sleep(.02)
        if bridge.snapshot()[2]:raise TimeoutError('等待分段连接关闭超时')


def accelerated_class(base):
    class Accelerated(base):
        def __init__(self,*args,**kwargs):
            self.blob_file=None;self.blob_spans=[];self.temporary=None
            super().__init__(*args,**kwargs)

        def prepare(self,spans):
            executable=engine_path()
            if not executable:
                self.notify('engine',name='内置引擎',message='使用内置引擎；安装 aria2 后可并发加速')
                return
            spans=list(dict.fromkeys(spans))
            total=sum(length for _,length in spans)
            if not total:return
            if total+self.total>self.budget:raise ValueError('所需分区数据超过流量上限')
            if any(not 0<=offset<offset+length<=self.size for offset,length in spans):
                raise ValueError('分区数据范围无效')
            TEMP_ROOT.mkdir(parents=True,exist_ok=True)
            if shutil.disk_usage(TEMP_ROOT).free<total+16*1048576:raise OSError('临时下载空间不足')
            self.temporary=tempfile.TemporaryDirectory(prefix='job-',dir=TEMP_ROOT)
            self.notify('engine',name='aria2 · 最多 4 路',directory=self.temporary.name,message='aria2 加速已就绪')
            self.blob_file=download(self,spans,self.temporary.name,executable)
            position=0
            for offset,length in spans:
                self.blob_spans.append((offset,length,position));position+=length

        def at(self,offset,length):
            if self.blob_file:
                for start,size,position in self.blob_spans:
                    if start<=offset and offset+length<=start+size:
                        with self.blob_file.open('rb') as stream:
                            stream.seek(position+offset-start);data=stream.read(length)
                        if len(data)!=length:raise OSError('临时分区数据不完整')
                        return data
                raise ValueError('读取超出已下载分区数据')
            return super().at(offset,length)

        def close(self):
            try:
                if self.temporary:self.temporary.cleanup();self.temporary=None
            finally:super().close()
    return Accelerated
