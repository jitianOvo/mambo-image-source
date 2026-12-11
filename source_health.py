"""Local, expiring mirror health. A single missing file never bans a host."""
import json
import math
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit
from runtime_paths import CACHE_DIR

# Initial order came from small-sample checks on three devices; runtime failures trigger failover.
PREFERRED_HOSTS = (
    'bkt-sgp-miui-ota-update-alisgp.oss-ap-southeast-1.aliyuncs.com',
    'bn.d.miui.com',
    'cdnorg.d.miui.com',
    'bigota.d.miui.com',
    'hugeota.d.miui.com',
)


def source_priority(url):
    host = urlsplit(url).hostname
    return PREFERRED_HOSTS.index(host) if host in PREFERRED_HOSTS else len(PREFERRED_HOSTS)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                         suffix='.tmp', delete=False) as stream:
            name = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2)
        name.replace(path)
    finally:
        if name and name.exists():
            name.unlink()


class SourceHealth:
    def __init__(self, path=None, notify=lambda *a, **k: None, clock=time.time):
        self.path = Path(path or os.environ.get('MAMBO_SOURCE_HEALTH') or
                         CACHE_DIR / 'source-health.json')
        self.notify, self.clock = notify, clock
        self.data = {'version': 1, 'urls': {}, 'hosts': {}}
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding='utf-8'))
                if saved.get('version') != 1:
                    raise ValueError('unknown health schema')
                for section in ('urls', 'hosts'):
                    for key, entry in saved[section].items():
                        until = float(entry['until'])
                        if not math.isfinite(until):
                            raise ValueError('invalid cooldown')
                        entry['until'] = until
                        if section == 'hosts':
                            failures = {k: float(t) for k, t in entry.get('failures', {}).items()}
                            if not all(math.isfinite(t) for t in failures.values()):
                                raise ValueError('invalid failure timestamp')
                            entry['failures'] = failures
                        self.data[section][key] = entry
            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                self.data = {'version': 1, 'urls': {}, 'hosts': {}}
                self.notify('log', message=f'线路记录无法读取，重新检查：{exc}')

    def save(self):
        # Bound persisted URL history; expired entries need not remain forever.
        now = self.clock()
        self.data['urls'] = dict(sorted(
            ((url, entry) for url, entry in self.data['urls'].items() if entry['until'] > now),
            key=lambda item: item[1]['until'], reverse=True)[:512])
        try:
            atomic_json(self.path, self.data)
        except OSError as exc:
            self.notify('log', message=f'线路记录未能保存，本次任务仍使用内存记录：{exc}')

    def blocked_until(self, url):
        host = urlsplit(url).netloc
        return max(self.data['urls'].get(url, {}).get('until', 0),
                   self.data['hosts'].get(host, {}).get('until', 0))

    def available(self, url):
        return self.blocked_until(url) <= self.clock()

    def success(self, url):
        self.data['urls'].pop(url, None)
        self.data['hosts'].pop(urlsplit(url).netloc, None)
        self.save()

    def failure(self, url, exc):
        now = self.clock()
        self.data['urls'][url] = {'until': now + 1800, 'error': str(exc)}
        # Content/capability errors are file-local. A 404 is also file-local.
        code = getattr(exc, 'code', None)
        host_failure = isinstance(exc, OSError) and (code is None or code == 403 or code >= 500)
        if host_failure:
            host = urlsplit(url).netloc
            entry = self.data['hosts'].setdefault(host, {'until': 0, 'failures': {}})
            failures = {k: t for k, t in entry['failures'].items() if t > now - 86400}
            failures[urlsplit(url).path] = now
            entry['failures'] = dict(sorted(failures.items(), key=lambda item: item[1], reverse=True)[:16])
            if len(failures) >= 3:
                entry['until'] = now + (86400 if code == 403 else 1800)
            entry['error'] = str(exc)
        self.save()
