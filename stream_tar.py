"""Read ordinary Android images from a sequential gzip tar, never extract archive paths."""
import gzip
import hashlib
import io
import re
import tarfile
import tempfile
import os
import zlib
from pathlib import Path
from output_layout import firmware_folder

MIB = 1048576


def header(block):
    try:
        item = tarfile.TarInfo.frombuf(block, 'utf-8', 'replace')
    except tarfile.HeaderError as exc:
        raise ValueError('压缩包目录无效') from exc
    if item.size < 0 or item.size > 64*1024*MIB or item.type == tarfile.GNUTYPE_SPARSE:
        raise ValueError('压缩包条目大小异常')
    return item


def identity(name):
    match = re.search(r'(?i)(PD[0-9]+[a-z]*)_([A-Z]_[0-9][0-9A-Za-z.]+)',name)
    if match:
        return dict(brand='vivo / iQOO',model=match[1],version=match[2])
    return dict(brand='TAR',model='',version='')


def inspect_tar(remote,notify):
    prefix = remote.fetch(0,min(65536,remote.size))
    try:
        first = header(zlib.decompressobj(31).decompress(prefix,512))
    except zlib.error as exc:
        raise ValueError('压缩包头无效') from exc
    result = dict(**identity(first.name),stream_tar=True,archive_size=remote.size,
                  downloaded=remote.total,partitions=[dict(name=n,supported=True,confirmed=False)
                                                      for n in ('boot','init_boot')])
    notify('parsed',**result)
    return result


class Ranges:
    def __init__(self,remote,notify):
        self.remote,self.notify = remote,notify
        self.offset,self.buffer = 0,io.BytesIO()

    def read(self,n):
        data = self.buffer.read(n)
        if data or self.offset==self.remote.size:return data
        length = min(8*MIB,self.remote.size-self.offset)
        self.buffer = io.BytesIO(self.remote.fetch(self.offset,length))
        self.offset += length
        self.notify('scan',value=100*self.offset/self.remote.size)
        return self.buffer.read(n)


def extract_tar(remote,out,partition,organized,notify):
    from extractor import PartitionUnavailable
    remote.budget = remote.total + remote.size
    available = []
    try:
        with gzip.GzipFile(fileobj=Ranges(remote,notify),mode='rb') as stream:
            scanned = 0
            for index in range(100000):
                block = stream.read(512)
                if block == bytes(512):raise PartitionUnavailable(partition,available)
                item = header(block)
                if index==0:
                    info = identity(item.name)
                    if organized:out = firmware_folder(out,info['model'],info['version'])
                    target = out/(partition+'.img')
                    if target.exists():raise FileExistsError('Output already exists')
                scanned += 512 + ((item.size+511)//512)*512
                if scanned > 128*1024*MIB:raise ValueError('压缩包展开大小超限')
                match = re.fullmatch(r'(init_boot|boot)(?:_a)?(?:-verified)?\.img',item.name.split('/')[-1],re.I)
                if item.type in (tarfile.REGTYPE,tarfile.AREGTYPE) and match:
                    name = match[1].lower()
                    if name not in available:available.append(name)
                    if name == partition:
                        if not 4096 <= item.size <= (64 if name=='init_boot' else 256)*MIB:
                            raise ValueError('镜像大小异常')
                        image = stream.read(item.size)
                        if len(image)!=item.size or not image.startswith(b'ANDROID!'):
                            raise ValueError('镜像头或长度不一致')
                        break
                left = ((item.size+511)//512)*512
                while left:
                    chunk = stream.read(min(left,MIB))
                    if not chunk:raise ValueError('压缩包数据不完整')
                    left -= len(chunk)
            else:raise ValueError('压缩包条目过多')
    except (zlib.error,gzip.BadGzipFile,EOFError) as exc:
        raise ValueError('压缩包数据损坏') from exc
    digest = hashlib.sha256(image).hexdigest()
    out.mkdir(parents=True,exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=out,suffix='.part',delete=False)
    temp = Path(f.name)
    try:
        with f:f.write(image)
        if hashlib.sha256(temp.read_bytes()).hexdigest()!=digest:raise ValueError('SHA-256 mismatch')
        if os.name=='nt':temp.rename(target)
        else:os.link(temp,target)
    finally:temp.unlink(missing_ok=True)
    result = dict(output=str(target),size=len(image),sha256=digest,downloaded=remote.total)
    notify('done',value=100,**result)
    return result
