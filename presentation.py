"""User-facing device grouping and firmware search; no network requests."""
import re
from urllib.parse import urlsplit

SERIES = {
    '小米': ['数字系列', 'Fold 系列', 'Flip 系列', 'MIX 系列', 'Civi 系列', 'Max 系列', 'Note 系列', 'CC 系列', 'Play 系列', '其他系列'],
    '红米': ['K 系列', 'Turbo 系列', 'Note 系列', 'M 系列', '数字系列', 'X 系列', 'A 系列', 'S / Y 系列', 'Pro 系列', '其他系列'],
    '一加': ['数字系列', 'Ace 系列', 'Turbo 系列', 'Pad 系列', '其他系列'],
    'OPPO': ['Find 系列', 'Reno 系列', 'K 系列', 'A 系列', 'R 系列', 'Pad 系列', '其他系列'],
    '真我': ['GT 系列', 'Neo 系列', 'GT Neo 系列', '数字系列', 'Q 系列', 'V 系列', '其他系列'],
    '魅族': ['数字系列', 'Note 系列', 'Lucky 系列', '魅蓝系列', '其他系列'],
    '红魔': ['Pro 系列', 'Air 系列', '数字系列', 'Mars 系列', '平板系列', '其他系列'],
    '联想': ['Y700 系列', '其他系列'],
    'vivo': ['X 系列', 'S 系列', 'V 系列', 'T 系列', 'Y 系列', '平板系列', '其他系列'],
    'iQOO': ['数字系列', 'Neo 系列', 'Z 系列', 'U 系列', '平板系列', '其他系列'],
}


def phone_model(model):
    return not re.search(r'\bpad\b|平板|控制屏|车机', model['name'], re.I)


def _normalized(text):
    text = re.sub(r'^(小米|红米|xiaomi|redmi|mi)\s*', '', text, flags=re.I)
    return re.sub(r'[^a-z0-9]', '', text.casefold().replace('+', 'plus'))


def model_info(model):
    if model.get('provider'):
        brand, label = model['brand'], model['name']
        family = re.sub(r'\s*系列$', '', model.get('series', '其他')).strip()
        family = {'数字': '数字系列', 'ACE': 'Ace 系列', '魅蓝': '魅蓝系列',
                  '平板': '平板系列', '其他': '其他系列'}.get(family, family+' 系列')
        number = re.search(r'\d+', label)
        generation = model.get('generation', int(number[0]) if number else 0)
        variant = next((rank for rank,pattern in [(9,r'ultra|至尊'),(8,r'pro\s*max'),
                       (7,r'pro\+|pro\s*plus'),(6,r'pro'),(5,r'max'),(4,r'plus'),
                       (3,r'\d+s\b'),(2,r'\d+t\b')] if re.search(pattern,label,re.I)),0)
        return dict(brand=brand,series=family,label=label,generation=generation,variant=variant,
                    codename=model['codename'],model=model)
    original = re.sub(r'\s*\([^()]*\)\s*$', '', model['name']).strip()
    slug = urlsplit(model['url']).path.split('/rom/')[-1]
    brand = '红米' if slug.startswith('redmi-') or '红米' in original else '小米'
    body_slug = re.sub(r'^(xiaomi|redmi|mi)-', '', slug).split('-'+model['codename'].lower()+'-')[0]
    normalized_slug = _normalized(body_slug)
    candidates, inherited = [], brand
    for alias in re.split(r'\s*/\s*', original):
        if 'POCO' in alias.upper():
            inherited = 'POCO'
            continue
        prefix = re.match(r'^(小米|红米)\s*', alias)
        if prefix:
            inherited = prefix[1]
            alias = alias[prefix.end():]
        if inherited == brand:
            candidates.append(alias.strip())
    if not candidates:
        candidates = [original]
    best = max(candidates, key=lambda a: len(_normalized(a)) if normalized_slug.startswith(_normalized(a)) else 0)
    if '小米折叠屏手机' in best:
        best = 'MIX Fold'
    label = f'{brand} {best}'
    combined = best.casefold()+' '+body_slug.casefold()
    if brand == '小米':
        if 'fold' in combined: family = 'Fold 系列'
        elif 'flip' in combined: family = 'Flip 系列'
        elif 'mix' in combined: family = 'MIX 系列'
        elif 'civi' in combined: family = 'Civi 系列'
        elif re.match(r'cc', best, re.I) or body_slug.startswith('cc-'): family = 'CC 系列'
        elif re.match(r'note', best, re.I): family = 'Note 系列'
        elif re.match(r'max', best, re.I): family = 'Max 系列'
        elif 'play' in combined: family = 'Play 系列'
        elif re.match(r'\d', best): family = '数字系列'
        else: family = '其他系列'
    else:
        if re.match(r'k\d', best, re.I) or re.match(r'k\d', body_slug): family = 'K 系列'
        elif re.match(r'turbo', best, re.I): family = 'Turbo 系列'
        elif re.match(r'note', best, re.I): family = 'Note 系列'
        elif re.match(r'm\d', best, re.I): family = 'M 系列'
        elif re.match(r'10x', best, re.I): family = 'X 系列'
        elif re.match(r'\d', best) or best=='手机': family = '数字系列'
        elif re.match(r'a\d', best, re.I): family = 'A 系列'
        elif re.match(r'[sy]\d', best, re.I): family = 'S / Y 系列'
        elif re.match(r'pro', best, re.I): family = 'Pro 系列'
        else: family = '其他系列'
    number = re.search(r'(\d+)(?!\d|[gG]\b)', best)
    generation = int(number[1]) if number else 1
    variant = 0
    for rank, pattern in [(9,r'ultra|至尊'), (8,r'pro\s*max'), (7,r'pro\+|pro\s*plus'),
                          (6,r'pro|顶配'), (5,r'max|探索|电竞|游戏'), (4,r'plus'),
                          (3,r'\d+s\b'), (2,r'\d+t\b'), (-1,r'青春|lite|\bse\b')]:
        if re.search(pattern,best,re.I):
            variant=rank;break
    return {'brand':brand,'series':family,'label':label,'generation':generation,'variant':variant,
            'codename':model['codename'],'model':model}


def grouped_models(models, brand, query=''):
    tokens=query.casefold().split()
    groups={family:[] for family in SERIES[brand]}
    for model in models:
        if not model.get('provider') and not phone_model(model):continue
        info=model_info(model)
        searchable=(model['name']+' '+model['codename']+' '+info['label']).casefold()
        if info['brand']==brand and all(t in searchable for t in tokens):
            groups.setdefault(info['series'],[]).append(info)
    result=[]
    for family,items in groups.items():
        items.sort(key=lambda m:(-m['generation'],-m['variant'],m['label'].casefold(),m['codename']))
        if items:result.append((family,items))
    return result


def matches_firmware(release, query):
    kind='卡刷 recovery' if release.get('kind')=='recovery' else '线刷 fastboot'
    haystack=' '.join(str(release.get(k,'')) for k in ('filename','version','model','codename','date','channel','android'))+' '+kind
    return all(token in haystack.casefold() for token in query.casefold().split())


def friendly_error(message):
    text=message.casefold()
    for words,result in [(['链接已过期'],'链接已过期，请粘贴新直链。'),
                         (['目录服务','目录响应','公开目录','版本目录','机型目录','系列目录'],'目录暂不可用，请稍后刷新。'),
                         (['请刷新固件','版本已被替换'],'该版本已更新，请刷新固件后重选。'),
                         (['不含 payload.bin','payload.bin not found'],'该压缩包暂不支持分区解析。'),
                         (['下载链接已失效'],'下载链接已失效，请重新复制链接。'),
                         (['缺少 zstandard'],'缺少解码组件，请安装项目依赖。'),
                         (['签名链接无法访问'],'签名链接无法访问，请重新获取完整直链。'),
                         (['空间','disk space'],'保存位置的空间不足，请更换目录。'),
                         (['已存在','fileexists','output already exists'],'文件已存在，请查看保存目录或更换位置。'),
                         (['md5','sha-256','hash','损坏','不一致'],'文件检查未通过，请重新下载或更换保存位置。'),
                         (['所有备用','所有下载','all mirrors'],'暂时没有可用线路，请稍后重试。'),
                         (['timed out','timeout','超时'],'连接超时，请稍后重试。'),
                         (['403','forbidden'],'暂时无法访问下载线路，请稍后重试。'),
                         (['没有找到','未解析','未找到','expected exactly'],'未找到所需固件，请刷新列表或更换版本。')]:
        if any(word in text for word in words):return result
    return '暂时无法完成，请重试或查看记录。'
