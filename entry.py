"""Single-file executable dispatcher: GUI, workers and isolated updater helper."""
import os
import sys


def worker_streams():
    # A --windowed executable has no Python stdio objects even with inherited pipes.
    if os.name=='nt':
        import ctypes
        import msvcrt
        kernel=ctypes.windll.kernel32
        kernel.GetStdHandle.argtypes=[ctypes.c_ulong];kernel.GetStdHandle.restype=ctypes.c_void_p
        kernel.GetCurrentProcess.restype=ctypes.c_void_p
        kernel.DuplicateHandle.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.POINTER(ctypes.c_void_p),ctypes.c_ulong,ctypes.c_int,ctypes.c_ulong]
        for name,number in (('stdout',-11),('stderr',-12)):
            if getattr(sys,name) is not None:continue
            handle=kernel.GetStdHandle(number & 0xffffffff)
            if handle and handle!=ctypes.c_void_p(-1).value:
                duplicate=ctypes.c_void_p()
                process=kernel.GetCurrentProcess()
                if kernel.DuplicateHandle(process,handle,process,ctypes.byref(duplicate),0,False,2):
                    fd=msvcrt.open_osfhandle(duplicate.value,os.O_WRONLY)
                    setattr(sys,name,open(fd,'w',encoding='utf-8',buffering=1))
    if sys.stdout is None:sys.stdout=open(os.devnull,'w',encoding='utf-8')
    if sys.stderr is None:sys.stderr=open(os.devnull,'w',encoding='utf-8')
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8',line_buffering=True)


def run():
    args=sys.argv[1:]
    if args and args[0] in ('--worker-extractor','--worker-xiaomi_worker'):
        worker_streams();role=args[0];sys.argv=[sys.argv[0],*args[1:]]
        if role=='--worker-extractor':
            from extractor import main
        else:
            from xiaomi_worker import main
        return main()
    if args and args[0]=='--apply-update':
        if len(args)!=2:raise ValueError('更新计划参数无效')
        from update_install import apply_update
        try:apply_update(args[1])
        except Exception as exc:
            if os.name=='nt':
                import ctypes
                ctypes.windll.user32.MessageBoxW(None,str(exc),'更新未完成，已保留恢复材料',0x10)
            return 1
        return 0
    if args and args[0]=='--smoke-test':
        if len(args)!=2:raise ValueError('验证输出参数无效')
        import json,tkinter as tk
        from pathlib import Path
        from app import App
        from app_info import VERSION
        from aria_engine import engine_path
        root=tk.Tk();root.withdraw();app=App(root);root.update()
        result={'version':VERSION,'title':root.title(),'aria2':bool(engine_path()),'frozen':bool(getattr(sys,'frozen',False))}
        from release_notes import bundled_notes
        result['bundled_notes']=bundled_notes()
        app.services.show_version_notes(True)
        app.services.ack_button.invoke()
        app.services.show_version_notes()
        result['announcement_acknowledged']=app.services.welcome is None and app.services.preferences.get('acknowledged_version')==VERSION
        app.on_close();Path(args[1]).write_text(json.dumps(result),encoding='utf-8');return 0
    from app import main
    if args:
        if len(args)!=2 or args[0]!='--updated-from':raise ValueError('未知启动参数')
        main(updated_from=args[1])
    else:main()
    return 0


if __name__=='__main__':
    sys.exit(run())
