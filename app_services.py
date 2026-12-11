"""Non-disruptive author/help pages and the optional Release update UI."""
import queue
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox,ttk

from app_info import AUTHOR_LINE,AUTHOR_MESSAGE,VERSION,NAME,QQ,REPOSITORY_URL
from app_icons import apply_window_icon
from runtime_paths import FROZEN
from release_notes import bundled_notes,plain_notes
from ui_theme import mica_titlebar
from updates import Preferences,check_release,download_update,DownloadCancelled,job_path,verify_manifest,version_tuple
from update_install import prepare_install,launch_helper,cleanup_installed

USAGE='''1. 选固件
在「固件目录」选择品牌、机型和系统版本。已有完整下载链接时，使用「直链解析」。

2. 下载镜像
选择 boot 或 init_boot，再点「下载分区」。没有 init_boot 的固件会提示选择存在的分区，不是下载故障。

3. 查找文件
统一保存在：outputs / 机型_系统版本 / boot.img 或 init_boot.img。
同一机型、同一版本的两个镜像放在一起，不再套多层目录。同名文件不会被覆盖；需重下时先移动原文件。

4. 下载整包
点「复制ROM链接」，交给浏览器或下载工具。软件本身只读取分区所需数据，不下载整个 ROM。

5. 更新软件
「检查更新」可查看 GitHub Release 更新日志。可以跳过本版，也可以下载并更新。下载校验后再选择「立即重启」。新版正常启动后才清理旧程序，下载的镜像和设置不会被删除。

每个版本的更新日志首次进入时展示一次；点「我知道了」后不再自动显示。'''


class AppServices:
    def __init__(self,app,preferences=None):
        self.app,self.root=app,app.root
        self.preferences=preferences or Preferences()
        self.events=queue.Queue();self.cancel=threading.Event()
        self.checking=False;self.downloading=False;self.closed=False
        self.available=None;self.ready_job=None;self.window=None;self.welcome=None
        self.status=tk.StringVar(value='')
        footer=ttk.Frame(self.root,padding=(20,4))
        footer.pack(side='bottom',fill='x',before=app.notebook)
        self.repository_button=ttk.Button(footer,text='GitHub 仓库',command=self.open_repository)
        self.repository_button.pack(side='left',padx=(0,10))
        ttk.Label(footer,text=AUTHOR_LINE,style='Muted.TLabel').pack(side='left')
        self.check_button=ttk.Button(footer,text='检查更新',command=lambda:self.check(True))
        self.check_button.pack(side='right')
        ttk.Button(footer,text='使用说明 / 关于',command=self.show_about).pack(side='right',padx=7)
        ttk.Label(footer,textvariable=self.status,style='Muted.TLabel').pack(side='right',padx=10)
        self.timer=self.root.after(120,self.poll)
        self.auto_timer=None;self.announcement_timer=None;self.check_window=None

    def open_repository(self):
        try:
            if not webbrowser.open(REPOSITORY_URL):self.status.set('未能打开浏览器')
        except OSError:self.status.set('未能打开浏览器')

    def busy(self):return self.app.process is not None or self.app.catalog_panel.process is not None

    def start(self):
        self.announcement_timer=self.root.after(500,self.show_version_notes)
        pending=self.preferences.get('pending_update')
        if isinstance(pending,str):
            try:
                job=job_path(pending)
                manifest=verify_manifest((job/'manifest.json').read_bytes(),(job/'manifest.sig').read_bytes())
                if version_tuple(manifest['version'])>version_tuple(VERSION) and (job/'new.exe').exists():
                    self.ready_job=job;self.status.set('更新已下载，等待重启')
            except (OSError,ValueError):self.preferences.set(pending_update=None)
        self.auto_timer=self.root.after(2000,self.auto_check)

    def auto_check(self):
        if self.closed:return
        last=self.preferences.get('last_update_check',0)
        if not isinstance(last,(int,float)):last=0
        if self.ready_job:
            if not self.busy() and not (self.welcome and self.welcome.winfo_exists()):self.show_update()
        elif time.time()-last>=6*3600:self.check(False)
        self.auto_timer=self.root.after(30*60*1000,self.auto_check)

    def dialog(self,title,width,height):
        w=tk.Toplevel(self.root);w.withdraw();w.title(title);w.transient(self.root)
        apply_window_icon(w);w.configure(bg='#eef2fa');w.resizable(True,True)
        self.root.update_idletasks()
        x=max(0,self.root.winfo_rootx()+(self.root.winfo_width()-width)//2)
        y=max(0,self.root.winfo_rooty()+(self.root.winfo_height()-height)//2)
        w.geometry(f'{width}x{height}+{x}+{y}');w.minsize(width,height)
        body=ttk.Frame(w,padding=(24,20));body.pack(fill='both',expand=True)
        w.deiconify();mica_titlebar(w)
        return w,body

    def header(self,body,title,subtitle):
        row=ttk.Frame(body);row.pack(fill='x',pady=(0,16))
        logo=self.app.logo_image.subsample(2,2)
        label=ttk.Label(row,image=logo);label.image=logo;label.pack(side='left',padx=(0,12))
        titles=ttk.Frame(row);titles.pack(side='left',fill='x',expand=True)
        ttk.Label(titles,text=title,font=('Microsoft YaHei UI',16,'bold')).pack(anchor='w')
        ttk.Label(titles,text=subtitle,style='Muted.TLabel').pack(anchor='w',pady=(4,0))

    def notes_area(self,body,notes,height=8):
        area=ttk.Frame(body,style='Card.TFrame');area.pack(fill='both',expand=True)
        text=tk.Text(area,height=height,wrap='char',font=('Microsoft YaHei UI',10),relief='flat',
                     borderwidth=0,highlightthickness=0,padx=14,pady=12,spacing1=3,spacing3=7,
                     background='#ffffff',foreground='#23314d',selectbackground='#dce8ff')
        text.insert('1.0',plain_notes(notes));text.configure(state='disabled')
        text.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(area,command=text.yview);scroll.pack(side='right',fill='y')
        text.configure(yscrollcommand=scroll.set)
        return text

    def current_notes(self):
        return self.saved_notes(VERSION,bundled_notes())

    def saved_notes(self,version,fallback):
        saved=self.preferences.get('installed_release_notes')
        if isinstance(saved,dict) and saved.get('version')==version and isinstance(saved.get('notes'),str):
            return saved['notes'][:30000]
        return fallback

    def show_version_notes(self,force=False):
        self.announcement_timer=None
        if self.closed:return
        if not force and self.preferences.get('acknowledged_version')==VERSION:return
        if self.busy() and not force:
            self.announcement_timer=self.root.after(2000,self.show_version_notes);return
        if self.welcome and self.welcome.winfo_exists():self.welcome.lift();return
        w,body=self.dialog('本次更新',540,420);self.welcome=w
        self.header(body,'本次更新 · '+VERSION,NAME+' · 每个版本仅提示一次')
        self.announcement_text=self.notes_area(body,self.current_notes())
        footer=ttk.Frame(body);footer.pack(side='bottom',fill='x',before=self.announcement_text.master,pady=(12,0))
        ttk.Label(footer,text=AUTHOR_LINE,style='Muted.TLabel').pack(anchor='w',pady=(0,2))
        actions=ttk.Frame(footer);actions.pack(fill='x',pady=(8,0))
        ttk.Button(actions,text='使用说明',command=lambda:(close(),self.show_about())).pack(side='left')
        def close():
            self.preferences.set(acknowledged_version=VERSION,welcome_hidden=True)
            w.destroy();self.welcome=None
        self.ack_button=ttk.Button(actions,text='我知道了',style='Accent.TButton',command=close)
        self.ack_button.pack(side='right');w.protocol('WM_DELETE_WINDOW',close)
        w.bind('<Escape>',lambda event:close())

    def show_about(self,first=False):
        if first:self.show_version_notes();return
        if self.welcome and self.welcome.winfo_exists():self.welcome.lift();return
        w,body=self.dialog('使用说明 / 关于',560,460);self.welcome=w
        self.header(body,NAME+' · '+VERSION,AUTHOR_LINE)
        ttk.Label(body,text=AUTHOR_MESSAGE,style='Muted.TLabel').pack(anchor='w',pady=(0,12))
        notes=self.notes_area(body,USAGE)
        actions=ttk.Frame(body);actions.pack(side='bottom',fill='x',before=notes.master,pady=(14,0))
        ttk.Button(actions,text='开源项目',command=lambda:webbrowser.open(REPOSITORY_URL)).pack(side='left')
        def copy_qq():self.root.clipboard_clear();self.root.clipboard_append(QQ)
        ttk.Button(actions,text='复制作者 QQ',command=copy_qq).pack(side='left',padx=6)
        def close():w.destroy();self.welcome=None
        ttk.Button(actions,text='更新日志',command=lambda:(close(),self.show_version_notes(True))).pack(side='left')
        ttk.Button(actions,text='关闭',command=close).pack(side='right')
        w.protocol('WM_DELETE_WINDOW',close)

    def show_check_result(self,message):
        if self.check_window and self.check_window.winfo_exists():self.check_window.destroy()
        w,body=self.dialog('检查更新',500,240);self.check_window=w
        self.header(body,'暂未发现可安装更新','当前版本 '+VERSION)
        ttk.Label(body,text=message,wraplength=450,justify='left').pack(fill='x',expand=True,anchor='nw')
        actions=ttk.Frame(body);actions.pack(fill='x',pady=(12,0))
        ttk.Button(actions,text='打开发布页',command=lambda:webbrowser.open(REPOSITORY_URL+'/releases')).pack(side='left')
        ttk.Button(actions,text='我知道了',style='Accent.TButton',command=w.destroy).pack(side='right')

    def check(self,manual=False):
        if self.ready_job:self.show_update();return
        if manual and self.available:self.show_update();return
        if self.checking or self.downloading:return
        self.checking=True;self.status.set('正在检查更新…')
        def work():
            try:
                result=check_release(skip=self.preferences.get('skip_version'),force=manual)
                self.events.put(('checked',(result,manual)))
            except Exception as exc:self.events.put(('check_error',(str(exc),manual)))
        threading.Thread(target=work,daemon=True).start()

    def show_update(self):
        if self.window and self.window.winfo_exists():self.window.lift();return
        if not self.available and not self.ready_job:return
        w,body=self.dialog('软件更新',560,470);self.window=w
        version=self.available['version'] if self.available else verify_manifest((self.ready_job/'manifest.json').read_bytes(),(self.ready_job/'manifest.sig').read_bytes())['version']
        self.header(body,'发现新版本 · '+version,'当前 '+VERSION+'  →  '+version)
        notes=self.available['notes'] if self.available else self.saved_notes(version,'更新已下载并校验，重启后完成安装。')
        self.update_notes_text=self.notes_area(body,notes)
        footer=ttk.Frame(body);footer.pack(side='bottom',fill='x',before=self.update_notes_text.master)
        self.progress=ttk.Progressbar(footer,maximum=100);self.progress.pack(fill='x',pady=(14,7))
        self.detail=tk.StringVar(value='已通过发布签名校验' if FROZEN else '源码运行中：请从 Release 下载单文件版，工程文件不会被覆盖')
        ttk.Label(footer,textvariable=self.detail,wraplength=510).pack(anchor='w')
        actions=ttk.Frame(footer);actions.pack(fill='x',pady=(14,0))
        self.install_button=ttk.Button(actions,text='立即重启' if self.ready_job else '下载并更新',style='Accent.TButton',command=self.restart if self.ready_job else self.download)
        self.install_button.pack(side='right')
        if not FROZEN:self.install_button.configure(state='disabled')
        if not FROZEN:
            ttk.Button(actions,text='打开发布页',command=lambda:webbrowser.open(REPOSITORY_URL+'/releases')).pack(side='right',padx=6)
        self.skip_button=ttk.Button(actions,text='跳过此版本',command=lambda:self.skip(version));self.skip_button.pack(side='left')
        if self.ready_job:self.skip_button.configure(state='disabled')
        self.later_button=ttk.Button(actions,text='稍后',command=self.close_update);self.later_button.pack(side='left',padx=8)
        w.protocol('WM_DELETE_WINDOW',self.close_update)

    def close_update(self):
        if self.downloading:
            if not messagebox.askyesno('取消下载','取消本次更新下载？当前版本不会改变。',parent=self.window):return
            self.cancel.set();self.detail.set('正在取消…');return
        if self.window:self.window.destroy();self.window=None

    def skip(self,version):
        self.preferences.set(skip_version=version)
        self.available=None
        self.status.set('已跳过 '+version)
        self.close_update()

    def download(self):
        if self.downloading or not self.available or not FROZEN:return
        self.cancel.clear();self.downloading=True
        self.install_button.configure(state='disabled');self.skip_button.configure(state='disabled');self.later_button.configure(text='取消下载')
        self.detail.set('正在下载更新…')
        def work():
            try:
                job=download_update(self.available,lambda **data:self.events.put(('progress',data)),self.cancel)
                self.events.put(('downloaded',job))
            except Exception as exc:self.events.put(('download_error',str(exc)))
        threading.Thread(target=work,daemon=True).start()

    def restart(self):
        if self.busy():messagebox.showinfo('稍后重启','请先结束当前下载，再重启更新。',parent=self.window);return
        if not self.ready_job or not FROZEN:return
        if not messagebox.askyesno('立即重启','关闭当前版本并启动新版？下载的镜像和设置会保留。',parent=self.window):return
        try:
            plan=prepare_install(self.ready_job);launch_helper(plan)
        except Exception as exc:messagebox.showerror('尚未更新',str(exc),parent=self.window);return
        self.app.on_close()

    def poll(self):
        if self.closed:return
        for _ in range(200):
            try:kind,data=self.events.get_nowait()
            except queue.Empty:break
            if kind=='checked':
                self.checking=False;result,manual=data
                self.preferences.set(last_update_check=time.time())
                if result['status']=='available':
                    self.available=result;self.status.set('发现新版 '+result['version'])
                    if manual or (not self.busy() and not (self.welcome and self.welcome.winfo_exists())):self.show_update()
                else:
                    self.status.set({'unpublished':'暂无公开更新','preparing':'发布文件准备中',
                                     'rate_limited':'更新查询受限','unavailable':'暂时无法检查更新'}.get(result['status'],result['message']))
                    if manual:self.show_check_result(result['message'])
            elif kind=='check_error':
                self.checking=False;message,manual=data;self.status.set('暂时无法检查更新')
                self.preferences.set(last_update_check=time.time())
                if manual:self.show_check_result(message)
            elif kind=='progress':
                self.progress['value']=100*data['received']/data['total']
                self.detail.set(f'{self.progress["value"]:.0f}%  ·  {data["received"]/1048576:.1f} / {data["total"]/1048576:.1f} MiB  ·  {data["speed"]/1048576:.1f} MiB/s')
            elif kind=='downloaded':
                self.downloading=False;self.ready_job=data;self.preferences.set(pending_update=str(data),installed_release_notes={'version':self.available['version'],'notes':self.available['notes'][:30000]})
                self.progress['value']=100;self.detail.set('下载和校验完成，可立即重启或稍后安装')
                self.install_button.configure(text='立即重启',command=self.restart,state='normal')
                self.skip_button.configure(state='disabled');self.later_button.configure(text='稍后')
                self.status.set('更新已下载，等待重启')
            elif kind=='download_error':
                self.downloading=False;self.detail.set(data);self.status.set('当前版本未改变')
                self.install_button.configure(state='normal' if FROZEN else 'disabled')
                self.skip_button.configure(state='normal');self.later_button.configure(text='稍后')
        self.timer=self.root.after(120,self.poll)

    def shutdown(self):
        self.closed=True;self.cancel.set()
        self.root.after_cancel(self.timer)
        if self.auto_timer:self.root.after_cancel(self.auto_timer)
        if self.announcement_timer:self.root.after_cancel(self.announcement_timer)
