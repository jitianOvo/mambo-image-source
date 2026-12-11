"""Run against the built single-file EXE; no external network or real ROMs."""
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from test_gui import Server,Handler
from test_extractor import fixture


def main():
    exe=Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory() as directory:
        base=Path(directory);env=dict(os.environ,MAMBO_DATA_DIR=str(base/'data'))
        def run(*args):
            result=subprocess.run([str(exe),*map(str,args)],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
            assert result.returncode==0,(result.returncode,result.stderr.decode('utf-8',errors='replace'))
            return [json.loads(line) for line in result.stdout.decode('utf-8').splitlines()]
        run('--smoke-test',base/'smoke.json')
        smoke=json.loads((base/'smoke.json').read_text(encoding='utf-8'))
        assert smoke['frozen'] and smoke['aria2'],smoke
        assert smoke['announcement_acknowledged'] and '未附带' not in smoke['bundled_notes'] and smoke['bundled_notes'],smoke
        (base/'task.json').write_text(json.dumps({'brand':'联想'},ensure_ascii=False),encoding='utf-8')
        events=run('--worker-xiaomi_worker','models','--input',base/'task.json')
        assert len(next(e['data'] for e in events if e['event']=='models'))==4
        server=Server(('127.0.0.1',0),Handler)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        folders=[]
        try:
            for part in ('boot','init_boot'):
                events=run('--worker-extractor',f'http://127.0.0.1:{server.server_port}/{part}.zip',
                           '--partition',part,'--output',base/'outputs','--organized-output','--json-events')
                done=next(e for e in events if e['event']=='done');output=Path(done['output'])
                assert output.read_bytes()==fixture()[1]
                assert any(e.get('engine')=='aria2' for e in events)
                folders.append(output.parent)
        finally:server.shutdown();server.server_close()
        assert folders[0]==folders[1] and folders[0].parent==base/'outputs'
        assert {p.name for p in folders[0].iterdir()}=={'boot.img','init_boot.img'}
    print('PASS: standalone Tk, bundled notes, one-time acknowledgement, UTF-8 workers, 4 catalog models, bundled aria2, boot/init_boot hashes, one output folder')


if __name__=='__main__':main()
