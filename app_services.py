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

首次欢迎页可关闭；这里的「使用说明 / 关于」随时可以重新打开。'''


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
        ttk.Label(footer,text=AUTHOR_LINE,style='Muted.TLabel').pack(side='left')
        self.check_button=ttk.Button(footer,text='检查更新',command=lambda:self.check(True))
        self.check_button.pack(side='right')
        ttk.Button(footer,text='使用说明 / 关于',command=self.show_about).pack(side='right',padx=7)
        ttk.Label(footer,textvariable=self.status,style='Muted.TLabel').pack(side='right',padx=10)
        self.timer=self.root.after(120,self.poll)
        self.auto_timer=None

    def busy(self):return self.app.process is not None or self.app.catalog_panel.process is not None

    def start(self):
        if not self.preferences.get('welcome_hidden',False):self.root.after(500,lambda:self.show_about(True))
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

    def show_about(self,first=False):
        if self.welcome and self.welcome.winfo_exists():self.welcome.lift();return
        if first and self.busy():return
        w=tk.Toplevel(self.root);self.welcome=w;w.title('欢迎使用' if first else '使用说明 / 关于')
        apply_window_icon(w);w.geometry('650x560');w.transient(self.root)
        body=ttk.Frame(w,padding=22);body.pack(fill='both',expand=True)
        ttk.Label(body,text=f'{NAME}  {VERSION}',font=('Microsoft YaHei UI',18,'bold')).pack(anchor='w')
        ttk.Label(body,text=AUTHOR_LINE,font=('Microsoft YaHei UI',11,'bold')).pack(anchor='w',pady=(8,3))
        ttk.Label(body,text=AUTHOR_MESSAGE,foreground='#2464aa').pack(anchor='w',pady=(0,12))
        area=ttk.Frame(body);area.pack(fill='both',expand=True)
        text=tk.Text(area,height=12,wrap='word',font=('Microsoft YaHei UI',10),relief='flat',padx=12,pady=12,background='#ffffff')
        text.insert('1.0',USAGE);text.configure(state='disabled');text.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(area,command=text.yview);scroll.pack(side='right',fill='y');text.configure(yscrollcommand=scroll.set)
        hidden=tk.BooleanVar(value=True)
        if first:ttk.Checkbutton(body,text='下次启动不再显示欢迎页',variable=hidden).pack(anchor='w',pady=(10,0))
        actions=ttk.Frame(body);actions.pack(fill='x',pady=(12,0))
        ttk.Button(actions,text='开源项目',command=lambda:webbrowser.open(REPOSITORY_URL)).pack(side='left')
        def copy_qq():self.root.clipboard_clear();self.root.clipboard_append(QQ)
        ttk.Button(actions,text='复制作者 QQ',command=copy_qq).pack(side='left',padx=8)
        def close():
            if first:self.preferences.set(welcome_hidden=hidden.get())
            w.destroy();self.welcome=None
        ttk.Button(actions,text='开始使用' if first else '关闭',style='Accent.TButton',command=close).pack(side='right')
        w.protocol('WM_DELETE_WINDOW',close)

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
        w=tk.Toplevel(self.root);self.window=w;w.title('软件更新');w.geometry('630x470');w.transient(self.root);apply_window_icon(w)
        body=ttk.Frame(w,padding=22);body.pack(fill='both',expand=True)
        version=self.available['version'] if self.available else verify_manifest((self.ready_job/'manifest.json').read_bytes(),(self.ready_job/'manifest.sig').read_bytes())['version']
        ttk.Label(body,text='新版本 '+version,font=('Microsoft YaHei UI',18,'bold')).pack(anchor='w')
        ttk.Label(body,text='当前版本 '+VERSION,style='Muted.TLabel').pack(anchor='w',pady=(3,12))
        area=ttk.Frame(body);area.pack(fill='both',expand=True)
        notes=tk.Text(area,height=10,wrap='word',font=('Microsoft YaHei UI',10),relief='flat',padx=12,pady=12)
        notes.insert('1.0',self.available['notes'] if self.available else '更新已下载并校验，重启后完成安装。')
        notes.configure(state='disabled');notes.pack(side='left',fill='both',expand=True)
        scroll=ttk.Scrollbar(area,command=notes.yview);scroll.pack(side='right',fill='y');notes.configure(yscrollcommand=scroll.set)
        self.progress=ttk.Progressbar(body,maximum=100);self.progress.pack(fill='x',pady=(14,7))
        self.detail=tk.StringVar(value='已通过发布签名校验' if FROZEN else '源码运行中：请从 Release 下载单文件版，工程文件不会被覆盖')
        ttk.Label(body,textvariable=self.detail,wraplength=570).pack(anchor='w')
        actions=ttk.Frame(body);actions.pack(fill='x',pady=(14,0))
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
                if result['status'] in ('current','available','skipped'):self.preferences.set(last_update_check=time.time())
                if result['status']=='available':
                    self.available=result;self.status.set('发现新版 '+result['version'])
                    if manual or (not self.busy() and not (self.welcome and self.welcome.winfo_exists())):self.show_update()
                else:
                    self.status.set(result['message'])
                    if manual:messagebox.showinfo('检查更新',result['message'],parent=self.root)
            elif kind=='check_error':
                self.checking=False;message,manual=data;self.status.set('暂时无法检查更新')
                if manual:messagebox.showinfo('检查更新',message,parent=self.root)
            elif kind=='progress':
                self.progress['value']=100*data['received']/data['total']
                self.detail.set(f'{self.progress["value"]:.0f}%  ·  {data["received"]/1048576:.1f} / {data["total"]/1048576:.1f} MiB  ·  {data["speed"]/1048576:.1f} MiB/s')
            elif kind=='downloaded':
                self.downloading=False;self.ready_job=data;self.preferences.set(pending_update=str(data))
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
