import os
import sys
from pathlib import Path

FROZEN=bool(getattr(sys,'frozen',False))
RESOURCE_ROOT=Path(__file__).resolve().parent
APP_DIR=Path(sys.executable).resolve().parent if FROZEN else RESOURCE_ROOT
DATA_DIR=Path(os.environ.get('MAMBO_DATA_DIR') or
              (Path(os.environ.get('LOCALAPPDATA') or Path.home())/'MamboImageSource' if FROZEN else APP_DIR/'cache'))
CACHE_DIR=DATA_DIR


def worker_command(module,*args):
    if module not in ('extractor','xiaomi_worker'):raise ValueError('Unknown worker')
    if FROZEN:return [sys.executable,'--worker-'+module,*map(str,args)]
    return [sys.executable,'-u',str(RESOURCE_ROOT/(module+'.py')),*map(str,args)]


def independent_environment():
    env=dict(os.environ)
    for key in list(env):
        if key.startswith('_PYI_'):env.pop(key)
    env['PYINSTALLER_RESET_ENVIRONMENT']='1'
    return env
