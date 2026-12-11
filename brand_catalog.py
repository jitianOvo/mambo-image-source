"""On-demand public OEM catalogs. No session signing or protected-site resolvers.

Violet's public ROM API contract and Lenovo MTM presets were referenced from
Smart-Paocai/VioletToolBox (GPL-3.0-or-later), RomDownload.cs at
3ad0c3177118fe7badce738da041c24552dc2747. Implementation is Python-specific.
"""
import hashlib
import http.client
import json
import re
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit, urlunsplit, unquote, urldefrag

from cache_store import CATALOG_TTL, TimedCache
from catalog import Catalog
from direct_links import normalize_url

BRANDS = ('小米', '红米', '一加', 'OPPO', '真我', '魅族', '红魔', '联想', 'vivo', 'iQOO')
VIOLET_BRANDS = {'一加': 'OnePlus', 'OPPO': 'OPPO', '真我': 'Realme', '魅族': '魅族'}
VIOLET_BASE = 'https://violettool.top/rom-api'
OPUS_BASE = 'https://opusrom.top'
OPUS_FILES = {'vivo': 'roms_vivo.js', 'iQOO': 'roms_iqoo.js', '红魔': 'roms_redmagic.js'}
LENOVO_URL = 'https://ptstpd.lenovo.com.cn/home/ConfigurationQuery/getPadFlashingMachine'
LENOVO_MODELS = (
    ('联想 Y700 二代', 'ZACW0006CN'), ('联想 Y700 三代', 'ZAEF0029CN'),
    ('联想 Y700 四代', 'ZAG40005CN'), ('联想 Y700 五代', 'ZAH20097CN'),
)
SOURCES = {'violet': '紫罗兰开放目录', 'lenovo': '联想官方', 'opusrom': 'OPUSROM · 国行'}


def stable_id(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()[:20]


def natural_key(value):
    return tuple((1, int(x)) if x.isdigit() else (0, x.casefold()) for x in re.split(r'(\d+)', value))


def device_label(raw, brand):
    text = unicodedata.normalize('NFKC', raw).strip()
    text = re.sub(r'^\[[^\]]+\]\s*', '', text)
    text = re.sub(r'\s*\([A-Z]{2,5}\d{2,6}[A-Z0-9]*\)\s*$', '', text)
    if brand == '一加':
        text = re.sub(r'^(?:OnePlus|一加)\s*', '一加 ', text, flags=re.I)
    elif brand == '真我':
        text = re.sub(r'^(?:真我\s*)?(?:Realme\s*)?', '', text, flags=re.I)
        text = '真我 ' + text
    elif brand == '红魔':
        text = re.sub(r'^(?:REDMAGIC|红魔)\s*', '红魔 ', text, flags=re.I)
    elif not text.casefold().startswith(brand.casefold()):
        text = brand + ' ' + text
    return re.sub(r'\s+', ' ', text).strip()


def device_key(label):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', label)).casefold()


def public_script_json(text, summary=False):
    """Decode only the observed JSON assignment envelope, never execute JavaScript."""
    prefix = r'\s*(?://[^\n]*\n\s*)*'
    prefix += (r'window\.ROMS_SUMMARY\s*=\s*' if summary else
               r'window\.ROMS_DB\s*=\s*\(window\.ROMS_DB\s*\|\|\s*\[\]\)\.concat\(\s*')
    match = re.match(prefix, text.lstrip('\ufeff'))
    if not match:
        raise ValueError('公开目录格式已变化')
    text = text.lstrip('\ufeff')
    value, end = json.JSONDecoder().raw_decode(text[match.end():])
    if text[match.end()+end:].strip() not in ((';', '') if summary else (');', ')')):
        raise ValueError('公开目录包含非 JSON 内容')
    if not isinstance(value, dict if summary else list):
        raise ValueError('公开目录格式无效')
    return value


def download_url(url):
    # Encode literal Unicode path components; signed queries are left byte-for-byte intact.
    url = normalize_url(url)
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%:@!$&'()*+,;=-._~"), parts.query, ''))


def download_headers(raw):
    if not isinstance(raw, dict):
        raise ValueError('下载请求头格式无效')
    result = {}
    for key, value in raw.items():
        canonical = {'user-agent': 'User-Agent', 'referer': 'Referer'}.get(str(key).lower())
        if not canonical or not isinstance(value, str) or not value or len(value) > 4096 or '\r' in value or '\n' in value:
            raise ValueError('此下载线路使用了不支持的请求头')
        if canonical == 'Referer':
            value = normalize_url(urldefrag(value)[0])
        result[canonical] = value
    return result


class BrandCatalog:
    def __init__(self, cache, notify=lambda *a, **k: None):
        self.cache = TimedCache(cache)
        self.notify = notify
        self.last_status = {}
        self.last_request = 0

    def request(self, url, payload=None, script=False):
        time.sleep(max(0, .35-(time.monotonic()-self.last_request)))
        self.last_request = time.monotonic()
        host = urlsplit(url)
        self.notify('log', message='读取目录：' + host.netloc + host.path)
        headers = {'User-Agent': 'MamboImageSource/0.8', 'Accept-Encoding': 'identity'}
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
            headers['Content-Type'] = 'application/json'
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=25) as response:
                data = response.read(8*1024*1024+1)
                if len(data) > 8*1024*1024:
                    raise ValueError('目录响应过大')
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            raise OSError(f'目录服务暂不可用（HTTP {status}），请稍后重试') from None
        text = data.decode('utf-8-sig')
        return text if script else json.loads(text)

    def api(self, path, **query):
        value = self.request(VIOLET_BASE+path+'?'+urlencode(query))
        if not isinstance(value, dict) or not isinstance(value.get('items'), list) or len(value['items']) > 10000:
            raise ValueError('目录服务返回格式异常')
        return value['items']

    def _cache_key(self, kind, item):
        if kind == 'models':
            brand = item if isinstance(item, str) else item['brand']
            return brand + ('/devices-v3' if brand == '红魔' else '')
        return item['brand'] + '/' + item['codename'] + ('/china-v2' if item['brand'] == '红魔' else '')

    def peek(self, kind, item, stale=True):
        if kind not in ('models', 'releases'):
            return None  # Expiring direct links are intentionally not persisted here.
        entry = self.cache.get('brand-'+kind, self._cache_key(kind, item), CATALOG_TTL, stale=stale)
        if not entry or not isinstance(entry['data'], list):
            return None
        brand = item if isinstance(item, str) else item['brand']
        required = ('name','codename','provider','series','brand') if kind == 'models' else (
            'version','filename','codename','provider','brand','release_id','model','kind','date','size_label')
        for row in entry['data']:
            if (not isinstance(row, dict) or row.get('brand') != brand
                    or not all(isinstance(row.get(k), str) for k in required)
                    or row.get('provider') not in SOURCES):
                return None
            expected = 'violet' if brand in VIOLET_BRANDS else 'lenovo' if brand == '联想' else 'opusrom'
            if row['provider'] != expected:
                return None
            if kind == 'models':
                if row['codename'] != expected+'-'+stable_id(brand,device_key(row['name'])):
                    return None
                if row.get('region') not in ('source','china') or not isinstance(row.get('url'),str):
                    return None
                if expected == 'violet':
                    aliases = row.get('aliases')
                    if not isinstance(aliases,list) or not 0 < len(aliases) <= 12:
                        return None
                    if any(not isinstance(a,dict) or not all(isinstance(a.get(k),str) and a[k] for k in ('series','device')) for a in aliases):
                        return None
                elif expected == 'lenovo' and (row['name'],row.get('mtm')) not in LENOVO_MODELS:
                    return None
                elif expected == 'opusrom' and row.get('website_only') is not True:
                    return None
            if brand == '红魔' and kind == 'models' and (row.get('catalog_scope') != 'all-devices-v3' or
                    not isinstance(row.get('china_versions'),int) or isinstance(row.get('china_versions'),bool) or row['china_versions']<0):
                return None
            if brand == '红魔' and (row.get('region_policy') != 'version-china-v2' or
                    (kind == 'releases' and not self.redmagic_china({'version': row['version']}))):
                return None
            if kind == 'releases' and row['codename'] != item['codename']:
                return None
            if kind == 'releases':
                if not all(isinstance(row.get(k),str) for k in ('channel','android','region','folder')):
                    return None
                if expected == 'violet':
                    query = row.get('query')
                    if (not isinstance(query,dict) or query.get('PackageType')!='full'
                            or query.get('Brand')!=VIOLET_BRANDS[brand] or query.get('Version')!=row['version']
                            or {'series':query.get('Series'),'device':query.get('Device')} not in item.get('aliases',[])
                            or row['release_id']!=stable_id(row['codename'],query)):
                        return None
                elif expected == 'opusrom' and row.get('website_only') is not True:
                    return None
        return entry

    def cached(self, kind, item, refresh, build):
        saved = self.peek(kind, item)
        if saved and saved['fresh'] and not refresh:
            self.last_status = dict(cached=True, stale=False, fetched_at=saved['fetched_at'])
            return saved['data']
        try:
            data = build()
        except (OSError, ValueError, http.client.HTTPException):
            if not saved:
                raise
            self.last_status = dict(cached=True, stale=True, fetched_at=saved['fetched_at'])
            self.notify('log', message='联网失败，使用过期缓存（不是最新结果）')
            return saved['data']
        data, stamp = data if isinstance(data,tuple) else (data,time.time())
        self.last_status = dict(cached=False, stale=False, fetched_at=stamp)
        try:
            self.cache.put('brand-'+kind, self._cache_key(kind,item), data, fetched_at=stamp)
        except OSError as exc:
            self.notify('log', message=f'目录缓存未能保存：{exc}')
        return data

    @staticmethod
    def model(brand, name, series, provider, **extra):
        return dict(name=name, brand=brand, series=series, provider=provider,
                    codename=provider+'-'+stable_id(brand,device_key(name)),
                    region='china' if provider=='opusrom' else 'source',
                    url=OPUS_BASE+'/' if provider=='opusrom' else VIOLET_BASE if provider=='violet' else LENOVO_URL,
                    **extra)

    def models(self, brand, refresh=False):
        if brand not in BRANDS[2:]:
            raise ValueError('不支持的品牌')
        def build():
            if brand in VIOLET_BRANDS:
                grouped = {}
                api_brand = VIOLET_BRANDS[brand]
                series = self.api('/series', packageType='full', brand=api_brand)
                if not all(isinstance(x,str) and len(x)<100 for x in series) or len(series)>30:
                    raise ValueError('系列目录格式异常')
                for family in series:
                    devices = self.api('/devices', packageType='full', brand=api_brand, series=family)
                    if not all(isinstance(x,str) and 0<len(x)<300 for x in devices):
                        raise ValueError('机型目录格式异常')
                    for raw in devices:
                        label = device_label(raw, brand)
                        key = device_key(label)
                        row = grouped.setdefault(key, self.model(brand,label,family,'violet',aliases=[]))
                        alias = {'series': family, 'device': raw}
                        if alias not in row['aliases']:
                            row['aliases'].append(alias)
                        if len(row['aliases']) > 12:
                            raise ValueError('机型别名过多，请更新目录适配')
                return list(grouped.values())
            if brand == '联想':
                return [self.model(brand,name,'Y700 系列','lenovo',mtm=mtm,generation=i+2)
                        for i,(name,mtm) in enumerate(LENOVO_MODELS)]
            if brand == '红魔':
                rows, stamp = self.opus_rows(brand, refresh)
                grouped = {}
                for row in rows:
                    if not isinstance(row,dict) or row.get('brand') != brand or not isinstance(row.get('deviceName'),str):
                        continue
                    versions = self.opus_versions(row)
                    label = device_label(row['deviceName'],brand)
                    row_model = grouped.setdefault(device_key(label),self.model(brand,label,self.redmagic_series(label),
                        'opusrom',website_only=True,region_policy='version-china-v2',catalog_scope='all-devices-v3',china_versions=0))
                    row_model['china_versions'] += sum(bool(self.redmagic_china(v)) for v in versions)
                return list(grouped.values()), stamp
            summary = public_script_json(self.request(OPUS_BASE+'/data/summary.js',script=True),summary=True)
            devices = summary.get('devices')
            if not isinstance(devices,list) or len(devices)>10000:
                raise ValueError('公开机型目录格式异常')
            grouped = {}
            for row in devices:
                if (not isinstance(row,dict) or row.get('brand')!=brand
                        or not self.domestic(row) or not isinstance(row.get('deviceName'),str)):
                    continue
                label = device_label(row['deviceName'],brand)
                key = device_key(label)
                grouped.setdefault(key,self.model(brand,label,str(row.get('series') or '其他'),'opusrom',
                                                    website_only=True))
            return list(grouped.values())
        return self.cached('models',brand,refresh,build)

    @staticmethod
    def redmagic_series(label):
        if re.search(r'tablet|平板',label,re.I):return '平板系列'
        if re.search(r'\bAir\b',label,re.I):return 'Air 系列'
        if re.search(r'\bPro\b',label,re.I):return 'Pro 系列'
        if re.search(r'\bMars\b',label,re.I):return 'Mars 系列'
        return '数字系列' if re.search(r'\d',label) else '其他系列'

    @staticmethod
    def redmagic_china(version):
        # Row-level "国行" is unreliable on this feed. Require explicit version-level China.
        fields = [version.get(k,'') for k in ('version','romName','recoveryApiVersion','region')]
        text = ' '.join(v for v in fields if isinstance(v,str))
        overseas = r'Europe|America|Other\s+Regions|Asia|Global|International|\b(?:EEA|EU|GB|IN)\b|海外|国际|欧洲|北美|印度|台湾|香港'
        return bool(re.search(r'\bChina\b|\bCN\b|中国大陆|国行',text,re.I)) and not re.search(overseas,text,re.I)

    @staticmethod
    def opus_versions(row):
        versions = row.get('versions',[])
        if not isinstance(versions,list) or len(versions)>10000 or any(not isinstance(v,dict) or not isinstance(v.get('version'),str) for v in versions):
            raise ValueError('公开版本目录格式异常')
        return versions

    def opus_rows(self, brand, refresh=False):
        key='opus-data-'+brand
        snapshot=self.cache.get('public-brand',key,CATALOG_TTL)
        if snapshot and isinstance(snapshot['data'],list) and not refresh:
            return snapshot['data'],snapshot['fetched_at']
        rows=public_script_json(self.request(OPUS_BASE+'/data/'+OPUS_FILES[brand],script=True))
        if len(rows)>10000:raise ValueError('公开版本目录过大')
        stamp=time.time()
        try:self.cache.put('public-brand',key,rows,fetched_at=stamp)
        except OSError as exc:self.notify('log',message=f'目录缓存未能保存：{exc}')
        return rows,stamp

    @staticmethod
    def domestic(row):
        return row.get('region') in ('国行','国行版','中国','中国大陆','CN','China')

    def matched_model(self, model):
        return next((m for m in self.models(model['brand']) if m['codename']==model['codename']),None)

    @staticmethod
    def release(model, version, identity, kind='recovery', **extra):
        date = re.search(r'(20\d{2})[-/]?(\d{2})[-/]?(\d{2})\s*$',version)
        return dict(provider=model['provider'],brand=model['brand'],codename=model['codename'],
                    model=model['name'],folder=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',model['name']),
                    region=model['region'],version=version,filename=version,kind=kind,
                    channel='公开目录',android='—',size_label='—',
                    date='-'.join(date.groups()) if date else '—',detail_url=model['url'],
                    release_id=stable_id(model['codename'],identity),**extra)

    def lenovo_package(self, mtm):
        result = self.request(LENOVO_URL, {'mtm':mtm})
        if not isinstance(result,dict) or result.get('code')!=200 or not isinstance(result.get('data'),list):
            raise ValueError('联想未返回此型号的固件')
        for row in result['data']:
            if isinstance(row,dict) and mtm in str(row.get('mtm','')).upper().replace(' ','').split(','):
                if not all(isinstance(row.get(k),str) and row[k] for k in ('latest_version','download_url','server_version_name')):
                    raise ValueError('联想固件信息不完整')
                return row
        raise ValueError('联想没有返回对应 MTM 的固件，不使用其他型号替代')

    def releases(self, model, refresh=False):
        matched = self.matched_model(model)
        if matched is None:
            raise ValueError('所选手机不在当前目录内，请刷新机型')
        def build():
            items = []
            stamp = time.time()
            if matched['provider']=='violet':
                for alias in matched['aliases']:
                    versions = self.api('/versions',packageType='full',brand=VIOLET_BRANDS[matched['brand']],**alias)
                    for row in versions:
                        if not isinstance(row,dict) or not isinstance(row.get('name'),str) or len(row['name'])>1000:
                            raise ValueError('版本目录格式异常')
                        name=row['name'].strip()
                        if name:
                            query=dict(PackageType='full',Brand=VIOLET_BRANDS[matched['brand']],
                                       Series=alias['series'],Device=alias['device'],Version=name)
                            items.append(self.release(matched,name,query,query=query))
            elif matched['provider']=='lenovo':
                row=self.lenovo_package(matched['mtm'])
                release=self.release(matched,row['latest_version'],row['server_version_name'],kind='fastboot',mtm=matched['mtm'])
                release['filename']=row['server_version_name']
                items.append(release)
            else:
                rows,stamp=self.opus_rows(matched['brand'],refresh)
                for row in rows:
                    if (not isinstance(row,dict) or row.get('brand')!=matched['brand'] or (matched['brand'] != '红魔' and not self.domestic(row))
                            or device_key(device_label(str(row.get('deviceName','')),matched['brand']))!=device_key(matched['name'])):
                        continue
                    for version in self.opus_versions(row):
                        if matched['brand'] == '红魔' and not self.redmagic_china(version):continue
                        raw=version['version']
                        r=self.release(matched,raw,raw,website_only=True)
                        if matched['brand'] == '红魔':r['region_policy']='version-china-v2'
                        r.update(date=str(version.get('releaseDate') or '—'),android=str(version.get('androidVersion') or '—'))
                        items.append(r)
            unique={}
            for row in items:
                unique.setdefault((row['version'],row['kind']),row)
            # Device codes are not chronological (e.g. PD2218 vs PD2217).
            # Prefer a publication date when the source actually supplies one.
            def order(row):
                date=row['date'] if re.fullmatch(r'\d{4}-\d{2}-\d{2}',row['date']) else ''
                return date,natural_key(row['version'])
            return sorted(unique.values(),key=order,reverse=True), stamp
        return self.cached('releases',matched,refresh,build)

    def package(self, release, refresh=False):
        model=next((m for m in self.models(release['brand']) if m['codename']==release['codename']),None)
        if model is None:
            raise ValueError('所选手机不在当前目录内')
        known=next((r for r in self.releases(model,refresh) if r['release_id']==release.get('release_id')),None)
        if known is None:
            raise ValueError('所选固件已不在版本列表中，请刷新固件')
        if known.get('website_only'):
            raise ValueError('请在 OPUSROM 网站获取链接，再使用直链解析')
        headers={}
        if model['provider']=='violet':
            result=self.request(VIOLET_BASE+'/download-link',known['query'])
            if not isinstance(result,dict):
                raise ValueError('目录服务没有返回下载链接')
            urls=result.get('links',[])
            options=result.get('linkOptions',[])
            if not isinstance(urls,list) or not isinstance(options,list):
                raise ValueError('下载链接格式异常')
            urls=urls+[item['url'] for item in options if isinstance(item,dict) and isinstance(item.get('url'),str)]
            headers=download_headers(result.get('requestHeaders') or {})
        else:
            row=self.lenovo_package(model['mtm'])
            if row['latest_version']!=known['version'] or row['server_version_name']!=known['filename']:
                raise ValueError('该版本已被替换，请刷新固件')
            urls=[row['download_url']]
        if not urls or len(urls)>20 or not all(isinstance(url,str) for url in urls):
            raise ValueError('目录服务没有返回可用直链，请稍后重试')
        urls=list(dict.fromkeys(download_url(url) for url in urls))
        name=unquote(urlsplit(urls[0]).path.rsplit('/',1)[-1])
        filename=name if re.search(r'\.(zip|tgz|7z|rar|exe)$',name,re.I) else known['filename']
        return {**known,'filename':filename,'mirrors':urls,'request_headers':headers,'md5':None}


class FirmwareCatalog(Catalog):
    """Compatibility facade: keep the existing Xiaomi catalog and cache contract."""
    def __init__(self, cache=None, notify=lambda *a, **k: None):
        super().__init__(cache,notify)
        self.brands=BrandCatalog(self.cache.parent/'brands',notify)

    def models(self, refresh=False, brand=None):
        if brand and brand not in BRANDS[:2]:
            result=self.brands.models(brand,refresh)
            self.last_status=self.brands.last_status
            return result
        return super().models(refresh)

    def peek(self, kind, item=None, stale=True):
        if item and (item.get('provider') or (kind=='models' and item.get('brand') not in BRANDS[:2])):
            return self.brands.peek(kind,item,stale)
        return super().peek(kind,item,stale)

    def releases(self, model, refresh=False):
        if model.get('provider'):
            result=self.brands.releases(model,refresh)
            self.last_status=self.brands.last_status
            return result
        return super().releases(model,refresh)

    def package(self, release, refresh=False):
        if release.get('provider'):
            result=self.brands.package(release,refresh)
            self.last_status=self.brands.last_status
            return result
        return super().package(release,refresh)
