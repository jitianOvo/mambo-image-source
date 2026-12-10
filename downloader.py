"""Bounded mirror checks and on-demand partition failover; no full-ROM downloader."""
import hashlib
import http.client
import math
import json
import re
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlsplit

from source_health import SourceHealth, source_priority
from cache_store import TimedCache, PROBE_TTL

SAMPLE = 128 * 1024
TAIL = 64 * 1024
NETWORK_ERRORS = (OSError, ValueError, http.client.HTTPException)


def request(url, start, end, etag=None, headers=None):
    headers = {**(headers or {}), 'Range': f'bytes={start}-{end}', 'Accept-Encoding': 'identity',
               'User-Agent': (headers or {}).get('User-Agent', 'MamboImageSource/0.8')}
    if etag:
        headers['If-Match'] = etag
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=12)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise


def range_response(response, start, end, total=None):
    match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('Content-Range', ''))
    if response.status != 206 or not match:
        raise ValueError('服务器未返回有效分段响应')
    a, b, size = map(int, match.groups())
    if a != start or b != min(end, size-1) or (total is not None and size != total):
        raise ValueError('分段范围/文件大小改变')
    return size, b-a+1


def read_exact(response, count, received=lambda count: None):
    chunks = []
    while count:
        try:
            data = response.read(min(count, 64 * 1024))
        except http.client.IncompleteRead as exc:
            received(len(exc.partial))
            raise
        if not data:
            raise OSError('响应提前结束')
        received(len(data))
        chunks.append(data)
        count -= len(data)
    return b''.join(chunks)


def probe(url, headers=None):
    start = time.monotonic()
    with request(url, 0, SAMPLE-1, **({'headers':headers} if headers else {})) as response:
        etag = response.headers.get('ETag')
        ranged = response.status == 206
        if ranged:
            size, count = range_response(response, 0, SAMPLE-1)
        elif response.status == 200:
            size = int(response.headers.get('Content-Length', '0'))
            count = min(size, SAMPLE)
        else:
            raise ValueError(f'HTTP {response.status}')
        if size <= 0:
            raise ValueError('缺少文件大小，无法确认链接')
        head = read_exact(response, count)
    if not head.startswith((b'PK',b'\x1f\x8b',b'7z\xbc\xaf\x27\x1c',b'Rar!\x1a\x07')):
        raise ValueError('不是可识别的固件压缩包（可能是错误页面）')
    tail_hash = None
    transferred = len(head)
    if ranged:
        offset = max(0, size-TAIL)
        with request(url, offset, size-1, etag, **({'headers':headers} if headers else {})) as response:
            _, count = range_response(response, offset, size-1, size)
            tail = read_exact(response, count)
        tail_hash = hashlib.sha256(tail).hexdigest()
        transferred += len(tail)
    elapsed = max(time.monotonic()-start, 0.001)
    return {'url': url, 'size': size, 'etag': etag, 'range': ranged,
            'head_sha256': hashlib.sha256(head).hexdigest(), 'tail_sha256': tail_hash,
            'speed': transferred/elapsed, 'seconds': elapsed, 'probe_bytes': transferred}


def compatible(a, b):
    return (a['size'] == b['size'] and a['head_sha256'] == b['head_sha256']
            and (not a['tail_sha256'] or not b['tail_sha256'] or a['tail_sha256'] == b['tail_sha256']))


class ProbeCache:
    def __init__(self, health, headers=None):
        self.health = health
        self.store = TimedCache(health.path.parent / 'probe-cache', clock=health.clock)
        self.header_key = json.dumps(headers, sort_keys=True) if headers else ''

    def key(self, url):
        return url + ('\0'+self.header_key if self.header_key else '')

    def get(self, url):
        if not self.health.available(url):
            return None
        entry = self.store.get('probe', self.key(url), PROBE_TTL)
        if not entry:
            return None
        data = entry['data']
        try:
            if (data['url'] != url or not isinstance(data['size'], int) or data['size'] <= 0
                    or not isinstance(data['range'], bool) or not isinstance(data['head_sha256'], str)
                    or (data['range'] and not isinstance(data['tail_sha256'], str))
                    or not math.isfinite(data['speed']) or data['speed'] < 0
                    or not math.isfinite(data['seconds']) or data['seconds'] <= 0
                    or not 0 < data['probe_bytes'] <= SAMPLE+TAIL
                    or not (data['etag'] is None or isinstance(data['etag'], str))):
                return None
            # Only known fields are returned, including records written by a newer app.
            return {key: data[key] for key in ('url', 'size', 'etag', 'range', 'head_sha256',
                                               'tail_sha256', 'speed', 'seconds', 'probe_bytes')}
        except (KeyError, TypeError, ValueError):
            return None

    def put(self, result):
        self.store.put('probe', self.key(result['url']), result)

    def delete(self, url):
        self.store.delete('probe', self.key(url))


class SourceScheduler:
    def __init__(self, urls, notify=lambda *a, **k: None, require_range=False, health=None, headers=None):
        self.urls = sorted(dict.fromkeys(urls), key=source_priority)
        if not self.urls:
            raise ValueError('没有可用下载地址')
        self.notify, self.require_range = notify, require_range
        self.health = health if health is not None else SourceHealth(notify=notify)
        self.headers = dict(headers or {})
        self.probes = ProbeCache(self.health, self.headers)
        self.tried = set()

    def good(self, result, cached=False):
        if not cached:
            try:
                self.probes.put(result)
            except OSError as exc:
                self.notify('log', message=f'线路缓存未能保存：{exc}')
            self.health.success(result['url'])
        self.notify('mirror', **result, status='可用', cached=cached,
                    message=f'{urlsplit(result["url"]).hostname} · 小样本 {result["speed"]/1048576:.2f} MiB/s')

    def fail(self, url, exc):
        try:
            self.probes.delete(url)
        except OSError as error:
            self.notify('log', message=f'线路缓存未能清除：{error}')
        self.health.failure(url, exc)
        self.notify('mirror', url=url, speed=0, status='不可用', message=f'{urlsplit(url).hostname}：{exc}')

    def skip(self, url):
        self.notify('mirror', url=url, speed=0, status='暂停',
                    message=f'{urlsplit(url).hostname} 在冷却期，跳过；可在“线路”中重新检查')

    def validate(self, result, reference=None):
        if self.require_range and not result['range']:
            raise ValueError('此源不支持分区下载')
        if reference is not None and not compatible(reference, result):
            raise ValueError('备用源大小或头尾样本不一致，不混用')

    def next_source(self, reference=None):
        """Ordinary action probes only the first working source. Backups are lazy."""
        for url in self.urls:
            if url in self.tried:
                continue
            self.tried.add(url)
            if not self.health.available(url):
                self.skip(url)
                continue
            try:
                result = self.probes.get(url)
                cached = result is not None
                if result is None:
                    result = probe(url, self.headers) if self.headers else probe(url)
                self.validate(result, reference)
                self.good(result, cached=cached)
                return result
            except NETWORK_ERRORS as exc:
                self.fail(url, exc)
        raise OSError('暂无可用线路，请稍后重试或在“线路”中重新检查')

    def recheck(self):
        """Explicit user request bypasses cooldown, bounded at one probe per URL."""
        self.notify('phase', message=f'探测 {len(self.urls)} 条线路（每源最多 192 KiB）')
        results = []
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {(pool.submit(probe,url,self.headers) if self.headers else pool.submit(probe,url)):url for url in self.urls}
            for future in as_completed(futures):
                url = futures[future]
                try:
                    result = future.result()
                    self.validate(result)
                    self.good(result)
                    results.append(result)
                except NETWORK_ERRORS as exc:
                    self.fail(url, exc)
        if not results:
            raise OSError('所有线路本次均不可用，请稍后重新检查')
        results.sort(key=lambda r: (source_priority(r['url']), -r['speed']))
        accepted = [results[0]]
        for result in results[1:]:
            if compatible(results[0], result):
                accepted.append(result)
            else:
                self.fail(result['url'], ValueError('备用源大小或头尾样本不一致，不混用'))
        return accepted


def rank_mirrors(urls, notify=lambda *a, **k: None, require_range=False, health=None):
    return SourceScheduler(urls, notify, require_range, health).recheck()


def pooled_remote_class():
    from extractor import Remote

    class PooledRemote(Remote):
        def __init__(self, sources, budget, notify, scheduler=None):
            self.sources = list(sources)
            self.failed = set()
            self.scheduler = scheduler
            super().__init__(sources[0]['url'], budget, notify)

        def fetch(self, start, length):
            if not 0 < length <= 32 * 1048576 or start < 0 or self.total + length > self.budget:
                raise ValueError('分段提取超过读取范围/流量预算')
            errors = []
            while True:
                if self.total + length > self.budget:
                    raise ValueError('分段提取超过流量预算（含失败请求已接收的数据）')
                source = next((s for s in self.sources if s['url'] not in self.failed), None)
                if source is None:
                    if self.scheduler is None:
                        break
                    try:
                        source = self.scheduler.next_source(self.sources[0])
                        self.sources.append(source)
                    except OSError as exc:
                        errors.append(str(exc))
                        break
                try:
                    headers = self.scheduler.headers if self.scheduler else None
                    with request(source['url'], start, start+length-1, source.get('etag'),
                                 **({'headers':headers} if headers else {})) as response:
                        size, count = range_response(response, start, start+length-1, source['size'])
                        if count != length:
                            raise ValueError('提取请求超出文件范围')
                        def received(count):
                            self.total += count
                            self.notify('transfer', downloaded=self.total, archive_size=size)
                        data = read_exact(response, count, received)
                    if self.size is not None and self.size != size:
                        raise ValueError('备用源文件大小不一致')
                    self.size = size
                    self.etag = source.get('etag')
                    self.ranges.append({'offset': start, 'length': length, 'url': source['url']})
                    self.notify('log', message=f'{urlsplit(source["url"]).hostname} · 读取 {length:,} 字节')
                    return data
                except NETWORK_ERRORS as exc:
                    self.failed.add(source['url'])
                    if self.scheduler is not None:
                        self.scheduler.fail(source['url'], exc)
                    errors.append(str(exc))
                    self.notify('log', message=f'当前分段读取失败，自动切源：{exc}')
            raise OSError('所有备用源的分段读取均失败：' + '; '.join(errors))
    return PooledRemote
