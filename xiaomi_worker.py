"""Isolated worker used by the catalog GUI; every stdout line is a JSON event."""
import argparse
import json
import sys
import threading
from pathlib import Path
from brand_catalog import FirmwareCatalog as Catalog
from downloader import SourceScheduler, pooled_remote_class
from extractor import extract, PartitionUnavailable
from aria_engine import accelerated_class
EVENT_LOCK=threading.Lock()


def emit(event, **values):
    with EVENT_LOCK:
        print(json.dumps({'event': event, **values}, ensure_ascii=False), flush=True)


def run(action, data, emit=emit):
    if action not in ('models', 'releases', 'package', 'probe', 'link', 'extract'):
        raise ValueError('不支持的任务')
    catalog = Catalog(notify=emit)
    if action == 'models':
        result = catalog.models(data.get('refresh', False), brand=data.get('brand'))
        emit('models', data=result, cache=catalog.last_status, brand=data.get('brand'))
    elif action == 'releases':
        result = catalog.releases(data['model'], data.get('refresh', False))
        emit('releases', data=result, cache=catalog.last_status)
    else:
        package = catalog.package(data['release'], data.get('refresh', False))
        emit('package', data=package, cache=catalog.last_status)
        if action == 'package':
            return
        if action == 'extract' and package['kind'] != 'recovery':
            raise ValueError('线刷包仅支持复制直链；下载分区请选择卡刷包')
        scheduler = SourceScheduler(package['mirrors'], emit, require_range=action == 'extract',
                                    headers=package.get('request_headers'))
        if action == 'probe':
            emit('ranked', data=scheduler.recheck())
            return
        emit('phase', message='探测首选线路…')
        primary = scheduler.next_source()
        if action == 'link':
            emit('link', url=primary['url'], filename=package['filename'])
        elif action == 'extract':
            remote = accelerated_class(pooled_remote_class())
            extract(primary['url'], data['output'], data.get('budget', 256)*1048576,
                    data.get('partition', 'init_boot'), emit,
                    remote_factory=lambda url, budget, notify: remote([primary], budget, notify, scheduler))



def main():
    parser = argparse.ArgumentParser(description='曼波镜像源 · 固件目录与下载任务')
    parser.add_argument('action', choices=['models', 'releases', 'package', 'probe', 'link', 'extract'])
    parser.add_argument('--input', required=True, help='JSON task file')
    args = parser.parse_args()
    try:
        run(args.action, json.loads(Path(args.input).read_text(encoding='utf-8')))
    except PartitionUnavailable as exc:
        emit('unavailable',partition=exc.partition,available=exc.available,message=exc.message)
        return 0
    except Exception as exc:
        emit('error', message=f'{type(exc).__name__}: {exc}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
