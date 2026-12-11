"""Signed OTA links: preserve query bytes; never regenerate or strip authentication."""
import re
import time
from urllib.parse import parse_qs, urlsplit, urlunsplit


def normalize_url(text):
    url = text.strip()
    markdown = re.fullmatch(r'\[[^\]\r\n]*\]\((https?://[^\s]+)\)', url, re.I)
    if markdown:
        url = markdown[1]
    elif url.startswith('<') and url.endswith('>'):
        url = url[1:-1]
    # Only remove copy/paste markup. Do not decode/re-encode the signed query.
    url = url.replace('\\&', '&').replace('&amp;', '&')
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise ValueError('请一次粘贴一个完整直链')
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        raise ValueError('请输入有效的 HTTP/HTTPS ROM ZIP 直链')
    if parts.username or parts.password:
        raise ValueError('链接不能包含用户名或密码')
    if parts.fragment:
        raise ValueError('请粘贴不带网页锚点的完整直链')
    return url


def signed_details(url):
    values = {k.casefold(): v for k, v in parse_qs(urlsplit(url).query).items()}
    signed = any(k in values for k in ('signature', 'sign', 'x-amz-signature', 'awsaccesskeyid'))
    expires = None
    try:
        raw = values.get('expires', [None])[0]
        expires = int(raw) if raw is not None else None
    except (TypeError, ValueError):
        pass
    return signed, expires


def report_url(url):
    parts = urlsplit(url)
    if parts.hostname == 'opusrom.top' and parts.path.startswith('/dl/'):
        # /dl/ contains a temporary access token, not just a filename.
        return urlunsplit((parts.scheme, parts.netloc, '/dl/[token omitted]/' + parts.path.rsplit('/', 1)[-1], '', ''))
    if signed_details(url)[0]:
        return urlunsplit((parts.scheme, parts.netloc, parts.path, '[signed query omitted]', ''))
    return url


def access_error(url, status):
    parts = urlsplit(url)
    if parts.hostname == 'opusrom.top' and parts.path.startswith('/dl/') and status in (401, 403, 404, 410):
        return '下载链接已失效或不可访问，请重新复制下载链接'
    signed, expires = signed_details(url)
    if signed and status in (401, 403):
        if expires is not None and expires <= time.time():
            return '链接已过期，请粘贴新直链'
        return '签名链接无法访问，请重新获取完整直链'
    return None


def firmware_identity(metadata):
    values = dict(line.split('=', 1) for line in metadata.splitlines() if '=' in line)
    build = values.get('post-build', '').split('/')
    brand = {'oneplus': '一加', 'realme': '真我', 'oppo': 'OPPO',
             'vivo': 'vivo / iQOO', 'iqoo': 'iQOO',
             'xiaomi': '小米', 'redmi': '红米', 'redmagic': '红魔', 'nubia': '努比亚 / 红魔'}.get(build[0].casefold(), '未知品牌')
    model = values.get('product_name') or values.get('hardware-device') or (build[1] if len(build) > 1 else '') or values.get('pre-device', '')
    version = values.get('version_name_show') or values.get('version_name') or values.get('ota_version') or values.get('post-version') or values.get('post-build-incremental', '')
    clean = lambda s: ''.join(c for c in s if c.isprintable())[:180]
    return {'brand': brand, 'model': clean(model), 'version': clean(version)}
