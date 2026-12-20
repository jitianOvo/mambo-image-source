"""Mambo Image Source: extract boot/init_boot from a remote OTA ZIP.
Supports stored payload.bin v2 with REPLACE/BZIP2/XZ/ZSTD/ZERO operations.
Never falls back to downloading a whole ROM. Does not flash devices.
"""
import argparse
import sys
import bz2
import hashlib
import io
import json
import lzma
import re
import struct
import time
import threading
import urllib.error
import urllib.request
import zipfile
from urllib.parse import urlsplit
from pathlib import Path
from direct_links import normalize_url, report_url, access_error, firmware_identity
import zstd_codec

LIMIT = 32 * 1024 * 1024
DEFAULT_BUDGET = 256 * 1024 * 1024


class PartitionUnavailable(ValueError):
    def __init__(self,partition,available):
        self.partition,self.available=partition,available
        self.message=f'此固件没有 {partition} 分区'
        if partition=='init_boot' and 'boot' in available:self.message+='，请选择 boot'
        super().__init__(f'Expected exactly one {partition} partition; available: '+', '.join(available))


def console_event(event, **values):
    message = values.get('message')
    if message:
        print(message, flush=True)


def validate_url(url):
    return normalize_url(url)


class Remote(io.RawIOBase):
    def __init__(self, url, budget=DEFAULT_BUDGET, notify=console_event):
        self.notify = notify
        self.budget = budget
        self.url, self.pos, self.total = url, 0, 0
        self.request_url = url
        self.size, self.etag = None, None
        self.cache_start, self.cache = 0, b''
        self.ranges = []
        self.first_byte = self.fetch(0, 1)
        if self.first_byte == b'\x1f':return
        # Cache the ZIP directory and signing comment in one request.
        self.cache_start = max(0, self.size - 131072)
        self.cache = self.fetch(self.cache_start, self.size - self.cache_start)

    def fetch(self, start, length):
        if not 0 < length <= LIMIT or start < 0:
            raise ValueError('Invalid or oversized range')
        if self.total + length > self.budget:
            raise ValueError('Network budget exceeded; increase --max-download-mib if needed')
        end = start + length - 1
        headers = {'Range': f'bytes={start}-{end}', 'Accept-Encoding': 'identity',
                   'User-Agent': 'Mozilla/5.0'}
        if self.etag:
            headers['If-Match'] = self.etag
        for attempt in range(3):
            if self.total + length > self.budget:
                raise ValueError('Network budget exceeded')
            try:
                req = urllib.request.Request(self.request_url, headers=headers)
                with urllib.request.urlopen(req, timeout=25) as response:
                    cr = response.headers.get('Content-Range', '')
                    match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', cr)
                    if response.status != 206 or not match:
                        raise ValueError('Server did not honor Range; download stopped')
                    a, b, size = map(int, match.groups())
                    if (a, b) != (start, end) or (self.size is not None and size != self.size):
                        raise ValueError('Content-Range mismatch')
                    etag = response.headers.get('ETag')
                    if self.etag is not None and etag != self.etag:
                        raise ValueError('Remote archive changed')
                    self.size, self.etag = size, etag
                    chunks, remaining = [], length
                    while remaining:
                        chunk = response.read(min(65536, remaining))
                        if not chunk:
                            break
                        self.total += len(chunk)
                        remaining -= len(chunk)
                        chunks.append(chunk)
                        self.notify('transfer', downloaded=self.total, archive_size=self.size)
                    data = b''.join(chunks)
                    if len(data) != length:
                        raise ValueError('Incomplete range response')
                    # Reuse only a successfully validated HTTP response's final URL.
                    # This avoids resolving a temporary /dl/ link on every range.
                    self.request_url = validate_url(getattr(response, 'url', self.request_url))
                self.ranges.append({'offset': start, 'length': length})
                self.notify('log', message=f'分段读取 {start}-{end} · {length:,} 字节')
                return data
            except (urllib.error.URLError, TimeoutError) as exc:
                if isinstance(exc, urllib.error.HTTPError):
                    exc.close()
                    message = access_error(self.url, exc.code)
                    if message:
                        raise ValueError(message) from None
                if isinstance(exc, urllib.error.HTTPError) and exc.code not in (408, 429, 500, 502, 503, 504):
                    raise
                if attempt == 2:
                    raise
                self.notify('log', message=f'网络请求重试 {attempt + 1}/2：{exc}')
                time.sleep(attempt + 1)

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        if whence not in (0, 1, 2):
            raise ValueError('Invalid whence')
        pos = offset + (0 if whence == 0 else self.pos if whence == 1 else self.size)
        if not 0 <= pos <= self.size:
            raise ValueError('Seek outside archive')
        self.pos = pos
        return pos

    def read(self, n=-1):
        n = min(self.size - self.pos, n if n >= 0 else self.size - self.pos)
        if not n:
            return b''
        if n > LIMIT:
            raise ValueError('Refusing full archive read')
        relative = self.pos - self.cache_start
        if not (0 <= relative and relative + n <= len(self.cache)):
            self.cache_start = self.pos
            self.cache = self.fetch(self.pos, min(self.size - self.pos, max(65536, n)))
            relative = 0
        result = self.cache[relative:relative + n]
        self.pos += n
        return result

    def at(self, offset, length):
        self.seek(offset)
        return self.read(length)


def varint(data, pos):
    result = 0
    for shift in range(0, 70, 7):
        if pos >= len(data):
            raise ValueError('Truncated protobuf varint')
        byte = data[pos]
        pos += 1
        result |= (byte & 127) << shift
        if byte < 128:
            return result, pos
    raise ValueError('Oversized protobuf varint')


def fields(data):
    result, pos = {}, 0
    while pos < len(data):
        key, pos = varint(data, pos)
        number, wire = key >> 3, key & 7
        if not number:
            raise ValueError('Invalid protobuf field')
        if wire == 0:
            value, pos = varint(data, pos)
        else:
            if wire == 2:
                length, pos = varint(data, pos)
            elif wire in (1, 5):
                length = 8 if wire == 1 else 4
            else:
                raise ValueError(f'Unsupported protobuf wire type {wire}')
            if pos + length > len(data):
                raise ValueError('Truncated protobuf field')
            value, pos = data[pos:pos + length], pos + length
        result.setdefault(number, []).append(value)
    return result


def one(message, number, default=None):
    values = message.get(number, [])
    if len(values) > 1:
        raise ValueError('Duplicate singular protobuf field')
    return values[0] if values else default


def decompress(blob, kind, maximum):
    if kind == 0:
        result = blob
    elif kind == 14:
        result = zstd_codec.decompress(blob, maximum)
    else:
        decoder = bz2.BZ2Decompressor() if kind == 1 else lzma.LZMADecompressor(memlimit=128 * 1024 * 1024)
        result = decoder.decompress(blob, max_length=maximum + 1)
        if not decoder.eof or decoder.unused_data:
            raise ValueError('Invalid or oversized compressed operation')
    if len(result) > maximum:
        raise ValueError('Operation larger than destination extents')
    return result.ljust(maximum, b'\0')


def read_payload(remote):
    with zipfile.ZipFile(remote) as archive:
        try:
            payload = archive.getinfo('payload.bin')
        except KeyError:
            raise ValueError('该压缩包不含 payload.bin，暂不支持解析') from None
        if payload.compress_type != zipfile.ZIP_STORED or payload.flag_bits & 1:
            raise ValueError('payload.bin must be stored uncompressed and unencrypted')
        metadata = ''
        if 'META-INF/com/android/metadata' in archive.namelist():
            metadata_entry = archive.getinfo('META-INF/com/android/metadata')
            if metadata_entry.file_size > 65536:
                raise ValueError('Oversized OTA metadata')
            metadata = archive.read(metadata_entry).decode('utf-8')
    local = remote.at(payload.header_offset, 30)
    if local[:4] != b'PK\x03\x04':
        raise ValueError('Invalid ZIP local header')
    name_len, extra_len = struct.unpack_from('<HH', local, 26)
    payload_start = payload.header_offset + 30 + name_len + extra_len
    header = remote.at(payload_start, 24)
    magic, major, manifest_length, signature_length = struct.unpack('>4sQQI', header)
    if magic != b'CrAU' or major != 2 or not 0 < manifest_length <= 16 * 1024 * 1024:
        raise ValueError('Unexpected payload header')
    manifest_data = remote.at(payload_start + 24, manifest_length)
    manifest = fields(manifest_data)
    block_size = one(manifest, 3, 4096)
    if block_size != 4096:
        raise ValueError('Unexpected block size')
    partitions = [fields(raw) for raw in manifest.get(13, [])]
    data_start = payload_start + 24 + manifest_length + signature_length
    if data_start > payload_start + payload.file_size:
        raise ValueError('Payload metadata exceeds entry size')
    return dict(payload=payload, metadata=metadata, payload_start=payload_start,
                manifest_length=manifest_length, manifest_data=manifest_data,
                block_size=block_size, partitions=partitions, data_start=data_start)


def inspect_url(url, budget=32*1024*1024, notify=console_event, remote_factory=Remote):
    url = validate_url(url)
    notify('phase', message='读取固件信息…')
    with remote_factory(url, budget, notify) as remote:
        if getattr(remote,'first_byte',None)==b'\x1f':
            from stream_tar import inspect_tar
            return inspect_tar(remote,notify)
        data = read_payload(remote)
        choices = []
        for raw in data['partitions']:
            name = one(raw, 1, b'').decode('utf-8', errors='replace')
            if name not in ('boot', 'init_boot'):
                continue
            info = fields(one(raw, 7, b''))
            ops = [fields(op) for op in raw.get(8, [])]
            size, digest = one(info, 1), one(info, 2)
            supported = (isinstance(size, int) and 0 < size <= (256 if name == 'boot' else 64)*1048576
                         and size % 4096 == 0 and isinstance(digest, bytes) and len(digest) == 32
                         and bool(ops) and all(one(op, 1) in (0, 1, 6, 8, 14) for op in ops))
            choice = {'name': name, 'size': size, 'supported': supported}
            if supported and any(one(op, 1) == 14 for op in ops) and not zstd_codec.available():
                choice.update(supported=False, reason='需要安装解码组件')
            choices.append(choice)
        result = {**firmware_identity(data['metadata']), 'url': report_url(url),
                  'archive_size': remote.size, 'partitions': choices,
                  'downloaded': remote.total, 'manifest_sha256': hashlib.sha256(data['manifest_data']).hexdigest()}
        notify('parsed', **result)
        return result


def extract(url, out, budget=DEFAULT_BUDGET, partition='init_boot', notify=console_event, remote_factory=Remote, organized=False, stream_size=None):
    opened=[]
    def factory(*args):
        remote=remote_factory(*args);opened.append(remote);return remote
    try:return _extract(url,out,budget,partition,notify,factory,organized,stream_size)
    finally:
        for remote in opened:remote.close()


def _extract(url, out, budget, partition, notify, remote_factory, organized=False, stream_size=None):
    url = validate_url(url)
    if partition not in ('boot', 'init_boot'):
        raise ValueError('分区仅支持 boot / init_boot')
    if not isinstance(budget, int) or not 1 <= budget <= 1024 * 1024 * 1024:
        raise ValueError('下载预算必须在 1 字节至 1024 MiB 之间')
    out = Path(out).resolve()
    output = out / f'{partition}.img'
    if not organized and output.exists():
        raise FileExistsError('Output already exists; originals will not be overwritten')
    notify('phase', message='读取远程 ZIP 目录与分区清单…')
    remote = remote_factory(url, budget, notify)
    if getattr(remote,'first_byte',None)==b'\x1f':
        from stream_tar import inspect_tar,extract_tar
        if stream_size is None:return inspect_tar(remote,notify)
        if stream_size != remote.size:raise ValueError('Remote archive changed')
        return extract_tar(remote,out,partition,organized,notify)
    data = read_payload(remote)
    payload, metadata, payload_start = data['payload'], data['metadata'], data['payload_start']
    if organized:
        from output_layout import firmware_folder
        identity=firmware_identity(metadata)
        out=firmware_folder(out,identity['model'],identity['version'])
        output=out/f'{partition}.img'
        if output.exists():
            raise FileExistsError('Output already exists; originals will not be overwritten')
    manifest_length, manifest_data = data['manifest_length'], data['manifest_data']
    block_size, partitions, data_start = data['block_size'], data['partitions'], data['data_start']
    selected = [p for p in partitions if one(p, 1) == partition.encode('ascii')]
    if len(selected) != 1:
        if not selected:
            names=[one(p,1,b'?').decode('utf-8',errors='replace') for p in partitions]
            raise PartitionUnavailable(partition,[name for name in names if name in ('boot','init_boot')])
        raise ValueError('Duplicate partition metadata')
    part = selected[0]
    if one(part, 7) is None:
        raise ValueError('Missing partition metadata')
    info = fields(one(part, 7))
    size, expected_hash = one(info, 1), one(info, 2)
    maximum = (256 if partition == 'boot' else 64) * 1024 * 1024
    if not isinstance(size, int) or not 0 < size <= maximum or size % block_size or not isinstance(expected_hash, bytes) or len(expected_hash) != 32:
        raise ValueError(f'Invalid {partition} size or SHA-256')
    operations = [fields(raw) for raw in part.get(8, [])]
    if any(one(op, 1) not in (0, 1, 6, 8, 14) for op in operations):
        raise ValueError('Unsupported or delta operation; no image written')
    if any(one(op, 1) == 14 for op in operations):
        zstd_codec.backend()
    spans=[]
    for op in operations:
        if one(op,1)==6:continue
        offset,length=one(op,2,0),one(op,3,0)
        if (not isinstance(offset,int) or not isinstance(length,int) or offset<0
                or not 0<length<=LIMIT or data_start+offset+length>payload_start+payload.file_size):
            raise ValueError('Operation data outside payload')
        spans.append((data_start+offset,length))
    accelerated=hasattr(remote,'prepare')
    if accelerated:remote.prepare(spans)
    notify('progress', value=90 if getattr(remote,'blob_file',None) else 0,
           message=f'{partition} · {size / 1048576:.2f} MiB · {len(operations)} 个数据块')
    result = bytearray(size)
    coverage = bytearray((size + block_size - 1) // block_size)
    operation_report = []
    for index, op in enumerate(operations):
        kind, offset, length = one(op, 1), one(op, 2, 0), one(op, 3, 0)
        extents = [fields(e) for e in op.get(6, [])]
        spans = [(one(e, 1), one(e, 2)) for e in extents]
        capacity = 0
        for start, count in spans:
            if not isinstance(start, int) or not isinstance(count, int) or start < 0 or count <= 0 or (start + count) * block_size > size:
                raise ValueError('Invalid destination extent')
            if any(coverage[start:start + count]):
                raise ValueError('Overlapping destination extents')
            coverage[start:start + count] = b'\1' * count
            capacity += count * block_size
        if kind == 6:
            if length:
                raise ValueError('ZERO operation has unexpected data')
            decoded = bytes(capacity)
        else:
            absolute = data_start + offset
            if offset < 0 or not 0 < length <= LIMIT or absolute + length > payload_start + payload.file_size:
                raise ValueError('Operation data outside payload')
            blob = remote.at(absolute, length)
            blob_hash = one(op, 8)
            if blob_hash and hashlib.sha256(blob).digest() != blob_hash:
                raise ValueError('Operation SHA-256 mismatch')
            decoded = decompress(blob, kind, capacity)
        cursor = 0
        for start, count in spans:
            length_out = count * block_size
            result[start * block_size:(start + count) * block_size] = decoded[cursor:cursor + length_out]
            cursor += length_out
        operation_report.append({'index': index, 'type': kind, 'data_offset': offset,
                                 'data_length': length, 'extents': spans})
        value=(90+4*(index+1)/len(operations)) if getattr(remote,'blob_file',None) else 90*(index+1)/len(operations)
        notify('progress', value=value, message=f'数据块 {index + 1}/{len(operations)} 已还原')
    if not all(coverage):
        raise ValueError('Incomplete partition coverage')
    actual_hash = hashlib.sha256(result).digest()
    if actual_hash != expected_hash:
        raise ValueError('Partition SHA-256 mismatch; no image written')
    if result[:8] != b'ANDROID!':
        raise ValueError('Invalid Android boot image magic')
    from app_info import NAME, VERSION, AUTHOR, QQ, REPOSITORY_URL
    report = {'extracted_by': {'application':NAME,'version':VERSION,'author':AUTHOR,'qq':QQ,'repository':REPOSITORY_URL},
              'url': report_url(url), 'archive_size': remote.size, 'etag': remote.etag,
              'downloaded_response_body_bytes': remote.total, 'partition': partition,
              'image_size': size, 'sha256': actual_hash.hex(),
              'payload_partition_hash_verified': True,
              'whole_ota_signature_verified': False,
              'payload_offset': payload_start, 'manifest_size': manifest_length,
              'manifest_sha256': hashlib.sha256(manifest_data).hexdigest(),
              'ota_metadata': metadata, 'operations': operation_report,
              'http_ranges': remote.ranges}
    out.mkdir(parents=True, exist_ok=True)
    notify('progress', value=95, message='分区 SHA-256 一致，保存并复核文件…')
    temporary = out / f'{partition}.img.part'
    with temporary.open('xb') as stream:
        stream.write(result)
    if hashlib.sha256(temporary.read_bytes()).digest() != expected_hash:
        raise ValueError('Saved image SHA-256 mismatch')
    temporary.rename(output)
    notify('done', value=100, output=str(output), size=size, sha256=actual_hash.hex(),
           downloaded=remote.total, message=f'{partition}.img 提取完成，SHA-256 校验通过')
    return report


def main():
    parser = argparse.ArgumentParser(description='曼波镜像源 · 远程 OTA boot/init_boot 提取')
    parser.add_argument('url', help='HTTP(S) direct URL of the OTA ZIP')
    parser.add_argument('-o', '--output', default='outputs', help='输出目录；不覆盖已有镜像')
    parser.add_argument('-p', '--partition', choices=('init_boot', 'boot'), default='init_boot', help='要提取的分区')
    parser.add_argument('--max-download-mib', type=int, default=256, help='下载预算，单位 MiB，默认 256')
    parser.add_argument('--json-events', action='store_true', help='输出 GUI 使用的 JSON 事件流')
    parser.add_argument('--inspect', action='store_true', help='只解析机型、版本和分区，不下载镜像')
    parser.add_argument('--engine',choices=('auto','builtin'),default='auto',help='auto 优先 aria2')
    parser.add_argument('--stream-size',type=int,help='确认顺序读取的压缩包字节数')
    parser.add_argument('--organized-output',action='store_true',help='统一保存到机型_系统版本文件夹')
    args = parser.parse_args()
    if not 1 <= args.max_download_mib <= 1024:
        parser.error('--max-download-mib must be between 1 and 1024')
    event_lock=threading.Lock()
    def notify(event, **values):
        if args.json_events:
            with event_lock:
                print(json.dumps({'event': event, **values}, ensure_ascii=False), flush=True)
        else:
            console_event(event, **values)
    try:
        if args.inspect:
            result = inspect_url(args.url, min(args.max_download_mib, 32)*1048576, notify)
            if not args.json_events:
                print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            from aria_engine import accelerated_class
            factory=accelerated_class(Remote) if args.engine=='auto' else Remote
            extract(args.url, args.output, args.max_download_mib * 1024 * 1024, args.partition, notify,remote_factory=factory,organized=args.organized_output,stream_size=args.stream_size)
    except PartitionUnavailable as exc:
        notify('unavailable',partition=exc.partition,available=exc.available,message=exc.message)
        return 0
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, lzma.LZMAError, EOFError, struct.error) as exc:
        notify('error', message=str(exc))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
