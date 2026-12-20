"""曼波镜像源 1.0.7 — Tkinter desktop entry point."""
import json
import os
import queue
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from extractor import validate_url
from xiaomi_ui import XiaomiPanel
from presentation import friendly_error
from ui_theme import apply_theme, hero, mica_titlebar
from download_status import download_text, TransferMeter
from aria_engine import stop_process, cleanup_job
from app_icons import ASSETS, apply_window_icon, set_app_id

from runtime_paths import APP_DIR, worker_command
from output_layout import firmware_folder
from app_info import VERSION, NAME
ROOT = APP_DIR
CST = timezone(timedelta(hours=8))


def make_command(url, output, partition, budget):
    url = validate_url(url)
    if partition not in ('boot', 'init_boot'):
        raise ValueError('请选择 boot 或 init_boot 分区')
    if not 1 <= int(budget) <= 1024:
        raise ValueError('下载预算应为 1–1024 MiB')
    return worker_command('extractor', url, '-o', str(output), '-p', partition,
                          '--max-download-mib', str(budget), '--json-events', '--organized-output')


class App:
    def __init__(self, root):
        self.root = root
        self.process = None
        self.events = queue.Queue()
        self.cancelled = False
        self.result = None
        self.failure = None
        self.action = 'extract'
        self.parsed_info = None
        self.parsed_url = None
        self.task_url = None
        self.current_output = None
        self.closing = False
        self.destroyed = False
        self.kill_timer = None
        self.url = tk.StringVar()
        self.partition = tk.StringVar(value='init_boot')
        self.output = tk.StringVar(value=str(ROOT / 'outputs'))
        self.budget = tk.StringVar(value='256')
        self.status = tk.StringVar(value='')
        self.downloaded = tk.StringVar(value='0 MB')
        self.archive_size = tk.StringVar(value='—')
        self.result_text = tk.StringVar()
        self.info_text = tk.StringVar(value='')
        root.title(f'{NAME} · v{VERSION}')
        apply_window_icon(root)
        root.geometry('1180x800')
        root.minsize(1080, 740)
        root.configure(bg='#f3f6fa')
        root.protocol('WM_DELETE_WINDOW', self.on_close)
        self.download_summary = tk.StringVar(value='')
        self.meter = TransferMeter()
        self.engine_directory = None
        self.unavailable = None
        self.transfer_total = 0
        self._build()
        from app_services import AppServices
        self.services=AppServices(self)
        saved = self.services.preferences.get('output_dir')
        if isinstance(saved,str) and saved.strip() and '\x00' not in saved and Path(saved).is_absolute():
            self.output.set(saved)
        self.output.trace_add('write', self.output_changed)
        self.output_timer = None
        mica_titlebar(root)
        self.url.trace_add('write', self.link_changed)
        root.bind('<Control-Return>', lambda event: self.catalog_panel.selected_task('extract') if self.notebook.index('current') == 0 else self.start())
        root.bind('<Escape>', lambda event: self.catalog_panel.cancel() if self.notebook.index('current') == 0 else self.cancel())
        self.timer = root.after(80, self.poll)

    def _build(self):
        apply_theme(self.root)
        self.logo_image = tk.PhotoImage(master=self.root, file=str(ASSETS / 'logo.png'))
        self.hero = hero(self.root, self.logo_image)
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill='both', expand=True)
        self.catalog_panel = XiaomiPanel(self.notebook, self.output)
        self.notebook.add(self.catalog_panel, text='固件目录')
        extraction_page = ttk.Frame(self.notebook)
        self.notebook.add(extraction_page, text='直链解析')
        body = ttk.Frame(extraction_page, padding=(26, 18, 26, 16))
        body.pack(fill='both', expand=True)
        ttk.Label(body, text='下载链接', font=('Microsoft YaHei UI', 11, 'bold')).pack(anchor='w')
        source = ttk.Frame(body)
        source.pack(fill='x', pady=(9, 4))
        self.url_entry = ttk.Entry(source, textvariable=self.url)
        self.url_entry.pack(side='left', fill='x', expand=True)
        self.parse_button = ttk.Button(source, text='解析链接', command=lambda: self.start(inspect_only=True))
        self.parse_button.pack(side='right', padx=(8, 0))
        self.paste_button = ttk.Button(source, text='粘贴链接', command=self.paste)
        self.paste_button.pack(side='right', padx=(8, 0))
        ttk.Label(body, textvariable=self.info_text, style='Muted.TLabel', wraplength=1000).pack(anchor='w', pady=(6, 0))

        settings = ttk.Frame(body, style='Card.TFrame', padding=12)
        settings.pack(fill='x', pady=(14, 12))
        ttk.Label(settings, text='镜像', style='Card.TLabel').grid(row=0, column=0, sticky='w', padx=(0, 12))
        self.radios = []
        for col, part in enumerate(('init_boot', 'boot'), 1):
            button = ttk.Radiobutton(settings, text=part, value=part, variable=self.partition)
            button.grid(row=0, column=col, sticky='w')
            self.radios.append(button)
        settings.columnconfigure(3, weight=1)
        destination = ttk.Frame(body)
        destination.pack(fill='x')
        ttk.Label(destination, text='保存到').pack(side='left', padx=(0, 12))
        self.output_entry = ttk.Entry(destination, textvariable=self.output)
        self.output_entry.pack(side='left', fill='x', expand=True)
        self.browse_button = ttk.Button(destination, text='选择目录', command=self.browse)
        self.browse_button.pack(side='right', padx=(8, 0))

        actions = ttk.Frame(body)
        actions.pack(fill='x', pady=(18, 0))
        self.start_button = ttk.Button(actions, text='下载分区', width=18, style='Accent.TButton', command=self.start)
        self.start_button.pack(side='left')
        self.cancel_button = ttk.Button(actions, text='停止', command=self.cancel, state='disabled')
        self.cancel_button.pack(side='left', padx=8)
        self.open_button = ttk.Button(actions, text='打开保存位置', command=self.open_output)
        self.open_button.pack(side='right')
        metrics = ttk.Frame(body)
        metrics.pack(fill='x', pady=(17, 8))
        ttk.Label(metrics, textvariable=self.status, style="Status.TLabel").pack(side='left')
        ttk.Label(metrics, textvariable=self.downloaded, foreground='#16857f', font=('Segoe UI', 12, 'bold')).pack(side='right')
        ttk.Label(metrics, text='已接收  ', style='Muted.TLabel').pack(side='right')
        self.progress = ttk.Progressbar(body, mode='determinate', maximum=100)
        self.progress.pack(fill='x')
        ttk.Label(body, textvariable=self.download_summary, style='Muted.TLabel').pack(anchor='w', pady=(7, 0))
        self.detail = ttk.Label(body, textvariable=self.result_text, style='Muted.TLabel', font=('Microsoft YaHei UI', 9), wraplength=800)
        self.detail.pack(anchor='w', pady=(7, 12))
        self.inputs = [self.url_entry, self.paste_button, self.parse_button, self.output_entry, self.browse_button, *self.radios]

    def output_changed(self,*_):
        self.current_output = self.catalog_panel.current_output = None
        if self.output_timer:self.root.after_cancel(self.output_timer)
        self.output_timer = self.root.after(450,self.remember_output)

    def remember_output(self):
        self.output_timer = None
        value = self.output.get().strip()
        if not value:return
        try:
            path = Path(value).expanduser().resolve()
            if path.exists() and not path.is_dir():return
            self.services.preferences.set(output_dir=str(path))
        except (OSError,ValueError,RuntimeError):
            self.services.status.set('保存路径未记住')

    def link_changed(self, *_):
        self.parsed_info = None
        self.parsed_url = None
        self.info_text.set('')
        if self.process is None:
            self.set_busy(False)

    def append_log(self, text):
        self.catalog_panel.append(text)

    def paste(self):
        try:
            self.url.set(self.root.clipboard_get().strip())
        except tk.TclError:
            self.status.set('剪贴板里没有可用文本')

    def browse(self):
        selected = filedialog.askdirectory(parent=self.root, initialdir=self.output.get() if Path(self.output.get()).is_dir() else str(ROOT))
        if selected:
            self.output.set(selected)

    def set_busy(self, busy):
        for widget in self.inputs:
            widget.configure(state='disabled' if busy else 'normal')
        self.start_button.configure(state='disabled' if busy else 'normal')
        self.cancel_button.configure(state='normal' if busy else 'disabled')
        if not busy and self.parsed_info is not None:
            available = {p['name'] for p in self.parsed_info['partitions'] if p['supported']}
            for radio in self.radios:
                radio.configure(state='normal' if radio['value'] in available else 'disabled')
            self.start_button.configure(state='normal' if available else 'disabled')

    def start(self, inspect_only=False):
        if self.process is not None:
            return
        try:
            url = validate_url(self.url.get())
            output = None
            if inspect_only:
                command = worker_command('extractor', url, '--inspect', '--json-events')
            else:
                if not self.output.get().strip():
                    raise ValueError('请选择输出目录')
                base = Path(self.output.get()).expanduser().resolve()
                if base.exists() and not base.is_dir():
                    raise ValueError('输出位置不是文件夹')
                partition = self.partition.get()
                if self.parsed_info is not None and self.parsed_url == url:
                    if not any(p['name'] == partition and p['supported'] for p in self.parsed_info['partitions']):
                        raise ValueError('当前固件不支持下载此分区')
                output = base
                command = make_command(url, output, partition, int(self.budget.get()))
                if self.parsed_info and self.parsed_info.get('stream_tar') and self.parsed_url == url:
                    size = self.parsed_info['archive_size']
                    if not messagebox.askyesno('顺序读取固件',f'需要从头读取，最多约 {size/1073741824:.2f} GiB。找到 {partition}.img 后停止，不保存整包。继续？',parent=self.root):return
                    command += ['--stream-size',str(size)]
                base.mkdir(parents=True, exist_ok=True)
            env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUNBUFFERED': '1'}
            self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            encoding='utf-8', errors='replace', env=env, cwd=ROOT,
                                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        except (ValueError, OSError) as exc:
            self.status.set('启动失败')
            self.result_text.set(str(exc))
            self.append_log(f'启动失败：{exc}')
            return
        self.cancelled, self.result, self.failure = False, None, None
        self.action = 'inspect' if inspect_only else 'extract'
        self.task_url = url
        if output is not None:
            self.current_output = output
        self.downloaded.set('0 MiB')
        self.meter.reset()
        self.transfer_total = 0
        self.download_summary.set('正在读取固件信息…')
        self.unavailable = None
        self.result_text.set(f'输出位置：{output}' if output else '')
        self.progress.configure(mode='indeterminate', value=0)
        self.progress.start(12)
        self.set_busy(True)
        self.status.set('正在准备…')
        self.append_log('开始解析直链' if inspect_only else f'开始提取 {partition}')
        threading.Thread(target=self.read_worker, args=(self.process,), daemon=True).start()

    def read_worker(self, process):
        try:
            with process.stdout:
                for line in process.stdout:
                    try:
                        event = json.loads(line)
                        if not isinstance(event, dict) or 'event' not in event:
                            raise ValueError('Not an event')
                    except (ValueError, TypeError):
                        event = {'event': 'log', 'message': line.rstrip()}
                    self.events.put(event)
        except Exception as exc:
            self.events.put({'event': 'error', 'message': str(exc)})
        finally:
            self.events.put({'event': 'exit', 'code': process.wait()})

    def handle_event(self, event):
        kind = event['event']
        message = event.get('message', '')
        if message:
            self.append_log(message)
        if kind == 'engine':
            self.engine_directory = event.get('directory')
            self.download_summary.set('正在连接…')
        elif kind == 'download':
            self.transfer_total=event['total']
            self.progress.stop()
            self.progress.configure(mode='determinate', value=100*event['completed']/event['total'] if event['total'] else 0)
            self.status.set('正在下载 ' + self.partition.get())
            self.download_summary.set(download_text(event))
            self.downloaded.set(f'{event["downloaded"] / 1048576:.1f} MiB')
        elif kind == 'unavailable':
            self.unavailable = event
            self.status.set('此固件没有 ' + event['partition'])
            self.result_text.set(message)
            self.parsed_info = {**(self.parsed_info if self.parsed_url==self.task_url and self.parsed_info else {}),'partitions': [{'name':n,'supported':True} for n in event['available']]}
            self.parsed_url = self.task_url
            if event['available']:self.partition.set(event['available'][0])
            self.download_summary.set('未开始分区下载 · 可选择现有分区后再下载')
        elif kind == 'scan':
            self.progress.stop()
            self.progress.configure(mode='determinate',value=event['value'])
            self.status.set(f"正在查找 {self.partition.get()} · 已扫描 {event['value']:.1f}%")
        elif kind == 'transfer':
            self.downloaded.set(f'{event["downloaded"] / 1048576:.1f} MiB')
            self.download_summary.set(self.meter.text(event['downloaded']))
            self.archive_size.set(f'{event["archive_size"] / 1073741824:.2f} GiB')
        elif kind in ('phase', 'progress'):
            self.status.set('正在解析…' if self.action == 'inspect' else '正在保存…' if event.get('value', 0) >= 95 else '正在校验与还原…' if event.get('value', 0) >= 90 else '正在提取…')
            if kind == 'progress':
                self.progress.stop()
                self.progress.configure(mode='determinate', value=100 if self.transfer_total else event['value'])
        elif kind == 'error':
            self.failure = message
        elif kind == 'done':
            self.result = event
            self.current_output = Path(event['output']).parent
            self.downloaded.set(f'{event["downloaded"]/1048576:.1f} MiB')
            self.download_summary.set(f'镜像 {event["size"]/1048576:.1f} MiB · 已接收 {event["downloaded"]/1048576:.1f} MiB · 写入校验通过')
        elif kind == 'parsed' and not self.cancelled:
            self.download_summary.set('顺序压缩包 · 分区待确认' if event.get('stream_tar') else '已读取分区清单')
            self.result = event
            self.parsed_info = event
            self.parsed_url = self.task_url
            names = [p['name'] for p in event['partitions'] if p['supported']]
            if 'init_boot' not in [p['name'] for p in event['partitions']] and 'boot' in names:
                self.result_text.set('此固件没有 init_boot，请选择 boot。')
            if self.partition.get() not in names and names:
                self.partition.set('init_boot' if 'init_boot' in names else names[0])
            identity = ' · '.join(v for v in (event['brand'], event['model'], event['version']) if v)
            reason = next((p.get('reason') for p in event['partitions'] if p.get('reason')), '暂无可下载分区')
            if event.get('stream_tar'):
                self.info_text.set(identity + f'  |  {event["archive_size"]/1073741824:.2f} GiB')
                return
            self.info_text.set(identity + ('  |  ' + ' / '.join(names) if names else '  |  ' + reason))
        elif kind == 'exit':
            if self.kill_timer:
                self.root.after_cancel(self.kill_timer)
                self.kill_timer = None
            self.progress.stop()
            self.process = None
            self.set_busy(False)
            if self.engine_directory:
                try:cleanup_job(self.engine_directory)
                except (OSError, ValueError) as exc:self.append_log(str(exc))
                self.engine_directory = None
            if self.result and self.result.get('stream_tar') and not self.cancelled and event['code']==0:
                self.status.set('已识别压缩包，选择分区后查找')
                self.progress.configure(mode='determinate',value=0)
                if self.action=='extract' and self.parsed_info is self.result:self.start()
                return
            if self.unavailable and not self.cancelled:
                self.status.set('此固件没有 ' + self.unavailable['partition'])
                self.progress.configure(mode='determinate', value=0)
            elif self.result and event['code'] == 0 and self.action == 'inspect' and not self.cancelled:
                available = any(p['supported'] for p in self.result['partitions'])
                self.status.set('解析完成，选择分区下载' if available else '已解析，未找到可下载的 boot / init_boot')
                self.progress.configure(mode='determinate', value=100)
            elif self.result and event['code'] == 0:
                self.status.set('提取完成')
                self.progress.configure(mode='determinate', value=100)
                self.result_text.set(f'文件：{self.result["output"]}')
                self.append_log(f'SHA-256：{self.result["sha256"]}')
            elif self.cancelled:
                self.status.set('已停止')
                self.download_summary.set('下载已停止')
                self.result_text.set('')
                self.append_log('任务已停止。')
                self.progress.configure(mode='determinate', value=0)
            else:
                self.status.set('解析失败' if self.action == 'inspect' else '提取失败')
                self.download_summary.set('未完成 · 可重新尝试')
                self.result_text.set(friendly_error(self.failure or ''))
                self.progress.configure(mode='determinate', value=0)

    def poll(self):
        for _ in range(200):
            try:
                self.handle_event(self.events.get_nowait())
                if self.destroyed:
                    return
            except queue.Empty:
                break
        if self.root.winfo_exists():
            self.timer = self.root.after(80, self.poll)

    def cancel(self):
        process = self.process
        if process is None or process.poll() is not None:
            return
        self.cancelled = True
        self.status.set('正在停止…')
        self.cancel_button.configure(state='disabled')
        stop_process(process)
        def force_stop():
            if process.poll() is None:
                process.kill()
        self.kill_timer = self.root.after(2000, force_stop)

    def open_output(self):
        path = self.current_output if self.current_output and self.current_output.exists() else Path(self.output.get()).expanduser()
        try:
            path.mkdir(parents=True, exist_ok=True)
            if os.name == 'nt':
                os.startfile(str(path))
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', str(path)])
            else:
                subprocess.Popen(['xdg-open', str(path)])
        except OSError as exc:
            self.append_log(f'打开目录失败：{exc}')

    def on_close(self):
        if self.process is not None or self.catalog_panel.process is not None or self.services.downloading:
            if not messagebox.askyesno('停止任务', '任务仍在运行，停止并退出？', parent=self.root):
                return
            self.closing = True
            self.cancel()
            self.catalog_panel.cancel()
            self.services.cancel.set()
            self.root.after(100, self.finish_close)
        else:
            self.finish_close()

    def finish_close(self):
        if self.destroyed:
            return
        if self.process is not None or self.catalog_panel.process is not None or self.services.downloading:
            self.root.after(100, self.finish_close)
            return
        if self.output_timer:
            self.root.after_cancel(self.output_timer)
            self.remember_output()
        self.catalog_panel.dispose()
        self.services.shutdown()
        self.root.after_cancel(self.timer)
        self.root.update_idletasks()
        self.destroyed = True
        self.root.destroy()


def main(updated_from=None):
    set_app_id()
    root = tk.Tk()
    app=App(root)
    def start():
        if updated_from:
            from update_install import acknowledge,cleanup_installed
            acknowledge(updated_from)
            def clean(attempt=0):
                try:done=cleanup_installed(updated_from)
                except OSError:done=False
                if not done and attempt<15:root.after(2000,lambda:clean(attempt+1))
            root.after(2000,clean)
        app.services.start()
    root.after(100,start)
    root.mainloop()


if __name__ == '__main__':
    main()
