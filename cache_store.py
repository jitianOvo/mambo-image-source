"""Small, versioned JSON caches for derived catalog data and recent probes."""
import copy
import hashlib
import json
import math
import time
from collections import OrderedDict
from pathlib import Path

from source_health import atomic_json

CATALOG_TTL = 6 * 3600
PROBE_TTL = 5 * 60


class TimedCache:
    def __init__(self, root, clock=time.time, max_entries=512):
        self.root = Path(root).resolve()
        self.clock, self.max_entries = clock, max_entries
        self.memory = OrderedDict()

    def path(self, kind, key):
        digest = hashlib.sha256((kind+'\0'+key).encode()).hexdigest()
        return self.root / (digest+'.json')

    def get(self, kind, key, ttl, stale=False):
        path = self.path(kind, key)
        try:
            stat = path.stat()
            if stat.st_size > 8*1024*1024:
                return None
            token = (stat.st_mtime_ns, stat.st_size)
            memo = self.memory.get(path)
            entry = memo[1] if memo and memo[0] == token else json.loads(path.read_text(encoding='utf-8'))
            stamp = entry['fetched_at']
            age = self.clock() - stamp
            if entry['schema'] != 1 or entry['kind'] != kind or entry['key'] != key:
                return None
            if not math.isfinite(stamp) or age < -60 or not isinstance(entry['data'], (list, dict)):
                return None
            self.memory[path] = (token, entry)
            self.memory.move_to_end(path)
            while len(self.memory) > 128:
                self.memory.popitem(last=False)
            if not stale and age >= ttl:
                return None
            return {**copy.deepcopy(entry), 'fresh': age < ttl}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            return None

    def put(self, kind, key, data, fetched_at=None, **metadata):
        entry = dict(schema=1, kind=kind, key=key, fetched_at=self.clock() if fetched_at is None else fetched_at,
                     data=data, **metadata)
        atomic_json(self.path(kind, key), entry)
        # Only this cache's disposable JSON records are pruned, never ROMs or HTML.
        files = []
        for path in self.root.glob('*.json'):
            try:
                if not path.is_symlink():
                    files.append((path.stat().st_mtime_ns, path))
            except FileNotFoundError:
                pass
        for _, path in sorted(files, key=lambda item:item[0])[:-self.max_entries]:
            self.remove_path(path)
        return entry

    def remove_path(self, path):
        if path.parent != self.root:
            raise ValueError('Cache path outside cache directory')
        self.memory.pop(path, None)
        path.unlink(missing_ok=True)

    def delete(self, kind, key):
        self.remove_path(self.path(kind, key))


def package_key(release):
    return json.dumps([release.get(k) for k in ('region','codename','kind','version','filename','detail_url')],
                      ensure_ascii=False, separators=(',', ':'))
