"""On-demand XiaomiROM catalog parser. Only series-listed China phones."""
import hashlib
import http.client
import json
import math
import os
import re
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urldefrag

from cache_store import CATALOG_TTL, TimedCache, package_key
from source_health import atomic_json

BASE = 'https://xiaomirom.com'
SERIES = BASE + '/series/'
from runtime_paths import CACHE_DIR
CACHE = Path(os.environ.get('MAMBO_CATALOG_CACHE', str(CACHE_DIR / 'catalog')))


class Node:
    def __init__(self, tag='', attrs=(), parent=None):
        self.tag, self.attrs, self.parent = tag, dict(attrs), parent
        self.children = []

    def walk(self, tag=None):
        if tag is None or self.tag == tag:
            yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk(tag)

    def text(self):
        return ' '.join((' '.join(c.text().split()) if isinstance(c, Node) else c) for c in self.children).strip()


class DOM(HTMLParser):
    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr'}

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.root = Node('root')
        self.stack = [self.root]
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in self.VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack)-1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def site_url(url):
    url = urldefrag(urljoin(BASE, url))[0]
    p = urlsplit(url)
    if p.scheme != 'https' or p.hostname != 'xiaomirom.com' or p.username or p.password:
        raise ValueError('目录页面必须来自 xiaomirom.com')
    return url


def parse_models(html):
    models = {}
    root = DOM(html).root
    for dt in root.walk('dt'):
        anchors = list(dt.walk('a'))
        if not anchors:
            continue
        a = anchors[0]
        path = urlsplit(urljoin(BASE, a.attrs.get('href', ''))).path
        match = re.fullmatch(r'/series/([a-zA-Z0-9_-]+)/?', path)
        if not match:
            continue
        name = a.text()
        if not re.search(r'小米|红米|\bxiaomi\b|\bredmi\b', name, re.I) or re.search(r'\bpad\b|平板|控制屏|车机', name, re.I):
            continue
        siblings = dt.parent.children
        dd = next((n for n in siblings[siblings.index(dt)+1:] if isinstance(n, Node)), None)
        if dd is None or dd.tag != 'dd':
            continue
        for region in dd.walk('a'):
            href = region.attrs.get('href', '')
            if '-china-fastboot-recovery-rom/' not in href:
                continue
            url = site_url(href)
            models[match[1]] = {'name': name, 'codename': match[1], 'url': url, 'region': 'china'}
    if not models:
        raise ValueError('未解析到国行手机目录，页面结构可能已变化')
    return list(models.values())


def parse_releases(html, model):
    entries, row = {}, None
    for node in DOM(html).root.walk():
        if node.tag == 'table':
            rows = list(node.walk('tr'))
            cells = list(rows[-1].walk('td')) if rows else []
            row = [c.text() for c in cells] if len(cells) >= 7 else None
        elif node.tag == 'a':
            href = urljoin(BASE, node.attrs.get('href', ''))
            part = urlsplit(href)
            if part.fragment not in ('china-recovery', 'china-fastboot') or not part.path.startswith('/download/'):
                continue
            if row is None or row[1].casefold() != model['codename'].casefold():
                continue
            filenames = re.findall(r'[A-Za-z0-9_.+-]+\.(?:zip|tgz)', node.parent.text())
            if len(filenames) != 1:
                continue
            kind = part.fragment.split('-')[1]
            if not filenames[0].endswith('.zip' if kind == 'recovery' else '.tgz'):
                continue
            entry = dict(model=model['name'], codename=model['codename'], region='china', kind=kind,
                         version=row[3], android=row[4], size_label=row[5], date=row[6],
                         channel='稳定版' if '-stable-' in part.path else '开发版/内测版',
                         filename=filenames[0], detail_url=site_url(href))
            entries[(kind, filenames[0])] = entry
    if not entries:
        raise ValueError('此机型未解析到国行卡刷/线刷版本')
    return sorted(entries.values(), key=lambda r: (r['date'], tuple(map(int, re.findall(r'\d+', r['version'])))), reverse=True)


def parse_package(html, release):
    for card in DOM(html).root.walk('div'):
        if 'card' not in card.attrs.get('class', '').split():
            continue
        heading = next(card.walk('h2'), None)
        if heading is None or heading.attrs.get('id') != 'china-' + release['kind']:
            continue
        values = {}
        for dl in card.walk('dl'):
            key = None
            for child in dl.children:
                if not isinstance(child, Node):
                    continue
                if child.tag == 'dt':
                    key = child.text()
                elif child.tag == 'dd' and key and 'line-break' not in child.attrs.get('class', ''):
                    values[key] = child.text()
                    key = None
        if values.get('文件名') != release['filename'] or values.get('设备代号') != release['codename']:
            raise ValueError('详情页文件名或机型与所选版本不一致')
        if values.get('区域') != '国行版':
            raise ValueError('详情页不是国行固件')
        urls = []
        for element in card.walk():
            if element.tag not in ('a', 'button') or '小米官方' not in element.text():
                continue
            links = [element.attrs.get('href', '')]
            links += re.findall(r"window\.open\(\s*['\"]([^'\"]+)['\"]", element.attrs.get('onclick', ''))
            for link in links:
                p = urlsplit(link)
                if p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password:
                    continue
                if p.path.rsplit('/', 1)[-1] != release['filename']:
                    continue
                if link not in urls:
                    urls.append(link)
        if not urls:
            raise ValueError('详情页没有找到该文件的官方备用链接')
        md5 = values.get('MD5', '').lower()
        return {**release, 'mirrors': urls, 'md5': md5 if re.fullmatch(r'[a-f0-9]{32}', md5) else None}
    raise ValueError('详情页缺少所选国行包类型')


class Catalog:
    def __init__(self, cache=None, notify=lambda *a, **k: None):
        self.cache = Path(cache or os.environ.get('MAMBO_CATALOG_CACHE') or CACHE)
        self.notify = notify
        self.parsed = TimedCache(self.cache / 'parsed')
        self.last_request = 0
        self.last_status = {}

    def page_path(self, url):
        return self.cache / (hashlib.sha256(site_url(url).encode()).hexdigest() + '.json')

    def _status(self, stamp, cached, stale=False):
        self.last_status = dict(fetched_at=stamp, cached=cached,
                                stale=stale or time.time()-stamp >= CATALOG_TTL)

    def fetch(self, url, refresh=False):
        url = site_url(url)
        path = self.page_path(url)
        cached = None
        try:
            if path.stat().st_size <= 8*1024*1024:
                cached = json.loads(path.read_text(encoding='utf-8'))
                stamp = cached['fetched_at']
                if (cached['url'] != url or not isinstance(cached['html'], str)
                        or not math.isfinite(stamp) or stamp > time.time()+60):
                    cached = None
                elif not refresh and time.time()-stamp < CATALOG_TTL:
                    self._status(stamp, True)
                    self.notify('log', message='使用目录缓存（6 小时内）')
                    return cached['html']
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            cached = None
        time.sleep(max(0, 1 - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        self.notify('log', message='读取目录：' + url)
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'MamboImageSource/0.7', 'Accept-Encoding': 'identity'})
            with urllib.request.urlopen(req, timeout=20) as response:
                site_url(response.url)
                data = response.read(4 * 1024 * 1024 + 1)
                if len(data) > 4 * 1024 * 1024:
                    raise ValueError('目录页面过大')
                html = data.decode('utf-8')
            if '<html' not in html.lower() or 'cf-chl-' in html:
                raise ValueError('目录站返回了非正常页面，未更新缓存')
        except (OSError, ValueError, http.client.HTTPException) as exc:
            if cached:
                self._status(cached['fetched_at'], True, stale=True)
                self.notify('log', message=f'联网失败，使用过期缓存（不是最新结果）：{exc}')
                return cached['html']
            raise
        stamp = time.time()
        try:
            atomic_json(path, dict(url=url, fetched_at=stamp, html=html))
        except OSError as exc:
            self.notify('log', message=f'目录缓存未能保存：{exc}')
        self._status(stamp, False)
        return html

    def _identity(self, kind, item=None):
        if kind == 'models':
            return SERIES, SERIES
        if kind == 'releases':
            return json.dumps([item['codename'], site_url(item['url'])]), item['url']
        if kind == 'package':
            return package_key(item), item['detail_url']
        raise ValueError('Unknown catalog cache kind')

    def _valid(self, kind, data, item):
        records = [data] if kind == 'package' else data
        required = ('name', 'codename', 'url', 'region') if kind == 'models' else (
            'model', 'codename', 'region', 'kind', 'version', 'android', 'size_label', 'date',
            'channel', 'filename', 'detail_url')
        if not isinstance(records, list) or not records:
            return False
        for row in records:
            if not isinstance(row, dict) or not all(isinstance(row.get(k), str) for k in required):
                return False
            if row['region'] != 'china':
                return False
            site_url(row['url'] if kind == 'models' else row['detail_url'])
            if kind != 'models' and (row['codename'] != item['codename'] or row['kind'] not in ('recovery', 'fastboot')):
                return False
        if kind == 'package':
            if package_key(data) != package_key(item) or not isinstance(data.get('mirrors'), list) or not data['mirrors']:
                return False
            for url in data['mirrors']:
                p = urlsplit(url)
                if (p.scheme not in ('http', 'https') or not p.hostname or p.username or p.password
                        or p.path.rsplit('/', 1)[-1] != data['filename']):
                    return False
        return True

    def peek(self, kind, item=None, stale=True):
        """Read-only lookup used by Tk; never performs network requests or HTML parsing."""
        try:
            key, url = self._identity(kind, item)
            entry = self.parsed.get(kind, key, CATALOG_TTL, stale=stale)
            if not entry or not self._valid(kind, entry['data'], item):
                return None
            path = self.page_path(url)
            if path.exists() and path.stat().st_mtime_ns != entry.get('source_mtime_ns'):
                return None
            return entry
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None

    def _read(self, kind, item, refresh, parser):
        saved = None if refresh else self.peek(kind, item, stale=False)
        if saved:
            self._status(saved['fetched_at'], True)
            return saved['data']
        key, url = self._identity(kind, item)
        data = parser(self.fetch(url, refresh))
        try:
            path = self.page_path(url)
            self.parsed.put(kind, key, data, fetched_at=self.last_status['fetched_at'],
                            source_mtime_ns=path.stat().st_mtime_ns if path.exists() else None)
        except OSError as exc:
            self.notify('log', message=f'列表缓存未能保存：{exc}')
        return data

    def models(self, refresh=False):
        return self._read('models', None, refresh, parse_models)

    def releases(self, model, refresh=False):
        matched = next((m for m in self.models() if m['codename'] == model['codename'] and m['url'] == model['url']), None)
        if matched is None:
            raise ValueError('此机型不在 series 的国行手机范围内')
        return self._read('releases', matched, refresh, lambda html: parse_releases(html, matched))

    def package(self, release, refresh=False):
        if release.get('region') != 'china':
            raise ValueError('仅支持国行固件')
        model = next((m for m in self.models() if m['codename'] == release.get('codename')), None)
        if model is None:
            raise ValueError('所选机型不在 series 国行手机目录内')
        known = self._read('releases', model, False, lambda html: parse_releases(html, model))
        if not any(all(r.get(k) == release.get(k) for k in ('kind', 'filename', 'detail_url', 'version')) for r in known):
            raise ValueError('所选固件不在该机型的国行版本列表中，请刷新版本')
        return self._read('package', release, refresh, lambda html: parse_package(html, release))
