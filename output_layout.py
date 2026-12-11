"""One firmware directory, shared by boot and init_boot, never nested by task."""
import hashlib
import re
import unicodedata
from pathlib import Path


def component(value,fallback):
    text=unicodedata.normalize('NFKC',str(value or '')).strip()
    text=re.sub(r'[<>:"/\\|?*\x00-\x1f]','_',text).strip(' .') or fallback
    text=re.sub(r'\s+',' ',text)
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?',text):text='_'+text
    if len(text)>65:text=text[:52]+'_'+hashlib.sha256(text.encode()).hexdigest()[:10]
    return text


def firmware_folder(base,model,version):
    base=Path(base).expanduser().resolve()
    name=component(model,'未识别机型')+'_'+component(version,'未识别版本')
    folder=base/name
    if folder.resolve().parent!=base or folder.is_symlink():raise ValueError('输出目录不在保存位置内')
    return folder
