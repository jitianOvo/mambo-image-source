"""Plain, inert release notes for both online prompts and first-run announcements."""
import re
from html.parser import HTMLParser
from app_info import VERSION
from runtime_paths import RESOURCE_ROOT


class PlainHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]
        self.hidden=0

    def handle_starttag(self,tag,attrs):
        if tag in ('script','style'):self.hidden+=1
        if not self.hidden and tag in ('p','div','br','li','h1','h2','h3','pre'):self.parts.append('\n')
        if not self.hidden and tag=='li':self.parts.append('• ')

    def handle_endtag(self,tag):
        if tag in ('script','style'):self.hidden=max(0,self.hidden-1)
        if not self.hidden and tag in ('p','div','li','h1','h2','h3','pre'):self.parts.append('\n')

    def handle_data(self,text):
        if not self.hidden:self.parts.append(text)


def plain_notes(text,html=False):
    text=str(text or '')[:30000]
    if html:
        parser=PlainHTML();parser.feed(text);text=''.join(parser.parts)
    else:
        text=re.sub(r'!\[([^\]]*)\]\([^\n)]*\)',r'\1',text)
        text=re.sub(r'\[([^\]]+)\]\([^\n)]*\)',r'\1',text)
        text=re.sub(r'^\s{0,3}#{1,6}\s+', '',text,flags=re.M)
        text=re.sub(r'^\s*[-*]\s+', '• ',text,flags=re.M)
        text=text.replace('**','').replace('`','')
    return re.sub(r'\n{3,}','\n\n',text).strip()


def bundled_notes(version=VERSION):
    try:text=(RESOURCE_ROOT/'docs/CHANGELOG.md').read_text(encoding='utf-8')
    except OSError:return '此版本未附带更新日志。'
    match=re.search(r'^## '+re.escape(version)+r'(?:\s[^\n]*)?\n(.*?)(?=^## |\Z)',text,re.M|re.S)
    return plain_notes(match.group(1)) if match else '此版本未附带更新日志。'
