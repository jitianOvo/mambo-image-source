"""User-focused firmware library. All network operations remain in a child process."""
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from brand_catalog import FirmwareCatalog as Catalog, BRANDS, SOURCES, OPUS_BASE
from downloader import ProbeCache
from source_health import SourceHealth, atomic_json
from app_icons import apply_window_icon

from download_status import download_text, TransferMeter
from aria_engine import stop_process, cleanup_job
from presentation import grouped_models, model_info, matches_firmware, friendly_error

from runtime_paths import APP_DIR, CACHE_DIR, worker_command
from output_layout import firmware_folder
ROOT = APP_DIR


class XiaomiPanel(ttk.Frame):
    def __init__(self, parent, output=None):
        super().__init__(parent, padding=(20, 12))
        self.process = None
        self.events = queue.Queue()
        self.models, self.filtered_models, self.releases = [], [], []
        self.package, self.result = None, None
        self.cancelled = False
        self.failure = None
        self.action = None
        self.destroyed = False
        self.kill_timer = None
        self.task_file = None
        self.using_saved_data = False
        self.selected_code = None
        self.catalog = Catalog()
        self.routes_cached = False
        self.brand = tk.StringVar(value='小米')
        self.filter_text = tk.StringVar()
        self.firmware_query = tk.StringVar()
        self.model_text = tk.StringVar()
        self.model_count = tk.StringVar()
        self.model_title = tk.StringVar(value='选择手机')
        self.region_text = tk.StringVar(value='国行')
        self.kind = tk.StringVar(value='全部')
        self.partition = tk.StringVar(value='init_boot')
        self.output = output if output is not None else tk.StringVar(value=str(ROOT / 'outputs'))
        self.status = tk.StringVar(value='选择手机，查看固件')
        self.traffic = tk.StringVar()
        self.count_text = tk.StringVar()
        self.filename_text = tk.StringVar()
        self.download_summary = tk.StringVar(value='准备就绪')
        self.meter = TransferMeter()
        self.engine_directory = None
        self.partition_options = {}
        self.transfer_total = 0
        self.busy_display = False
        self.status_selection = None
        self._build()
        self.status.trace_add('write', lambda *_: self.refresh_task_display())
        self.download_summary.trace_add('write', lambda *_: self.refresh_task_display())
        self.refresh_task_display()
        self.brand.trace_add('write', lambda *_: self.filter_models())
        self.filter_text.trace_add('write', lambda *_: self.filter_models())
        self.firmware_query.trace_add('write', lambda *_: self.render_releases())
        saved = self.catalog.peek('models')
        snapshot = CACHE_DIR / 'phones.json'
        if saved:
            self.models = saved['data']
            self.filter_models()
        elif snapshot.exists():
            try:
                data = json.loads(snapshot.read_text(encoding='utf-8'))
                if self.catalog._valid('models', data, None):
                    self.models = data
                    self.filter_models()
            except (OSError, ValueError, TypeError, KeyError):
                self.models = []
        self.timer = self.after(80, self.poll)

    def _build(self):
        self.brand_bar = ttk.Frame(self)
        self.brand_bar.pack(fill='x', pady=(0, 8))
        self.brand_buttons = []
        self.brand_columns = None
        for brand in BRANDS:
            button = ttk.Button(self.brand_bar, text=brand, width=6,
                                command=lambda name=brand: self.select_brand(name))
            self.brand_buttons.append(button)
        self.brand_bar.bind('<Configure>', self.arrange_brands)
        self.arrange_brands()
        layout = ttk.Frame(self)
        layout.pack(fill='both', expand=True)
        sidebar = ttk.Frame(layout, padding=(0, 0, 18, 0))
        sidebar.pack(side='left', fill='y')
        device_header=ttk.Frame(sidebar);device_header.pack(fill='x',pady=(0,5))
        ttk.Label(device_header,text='查找手机',style='Muted.TLabel').pack(side='left')
        ttk.Label(device_header,textvariable=self.model_count,style='Muted.TLabel').pack(side='right')
        self.search_entry = ttk.Entry(sidebar, textvariable=self.filter_text, width=25)
        self.search_entry.pack(fill='x', pady=(0, 10))
        devices = ttk.Frame(sidebar)
        devices.pack(fill='both', expand=True)
        self.device_tree = ttk.Treeview(devices, show='tree', selectmode='browse', height=18, style='Devices.Treeview')
        self.device_tree.column('#0', width=235, minwidth=210, stretch=True)
        self.device_tree.pack(side='left', fill='both', expand=True)
        scrollbar = ttk.Scrollbar(devices, command=self.device_tree.yview)
        scrollbar.pack(side='right', fill='y')
        self.device_tree.configure(yscrollcommand=scrollbar.set)
        self.device_tree.tag_configure('family', foreground='#748197', font=('Microsoft YaHei UI', 10, 'bold'))
        self.device_tree.bind('<<TreeviewSelect>>', self.device_selected)
        self.device_tree.bind('<ButtonRelease-1>', self.load_selected_device)
        self.device_tree.bind('<Return>', self.load_selected_device)
        self.refresh_button = ttk.Button(sidebar, text='更新机型', command=lambda: self.load_models(refresh=True))
        self.refresh_button.pack(side='bottom', fill='x', pady=(10, 0), before=devices)

        content = ttk.Frame(layout)
        content.pack(side='left', fill='both', expand=True)
        header = ttk.Frame(content)
        header.pack(fill='x')
        ttk.Label(header, textvariable=self.model_title, font=('Microsoft YaHei UI', 19, 'bold')).pack(side='left')
        ttk.Label(header, textvariable=self.region_text, foreground='#198c80', padding=(10, 3)).pack(side='left', padx=10)
        self.versions_button = ttk.Button(header, text='刷新固件', command=lambda: self.load_releases(refresh=True))
        self.versions_button.pack(side='right')
        search = ttk.Frame(content)
        search.pack(fill='x', pady=(8, 8))
        search_title=ttk.Frame(search);search_title.pack(side='left',padx=(0,10))
        ttk.Label(search_title,text='搜索固件').pack(anchor='w')
        ttk.Label(search_title,textvariable=self.count_text,style='Muted.TLabel',font=('Microsoft YaHei UI',8)).pack(anchor='w')
        self.firmware_entry = ttk.Entry(search, textvariable=self.firmware_query)
        self.firmware_entry.pack(side='left', fill='x', expand=True)
        self.clear_button = ttk.Button(search, text='清空', width=5, command=lambda: self.firmware_query.set(''))
        self.clear_button.pack(side='left', padx=(6, 12))
        self.kind_combo = ttk.Combobox(search, textvariable=self.kind, values=['全部', '卡刷包', '线刷包'], state='readonly', width=9)
        self.kind_combo.pack(side='right')
        self.kind_combo.bind('<<ComboboxSelected>>', lambda _: self.render_releases())
        lower = ttk.Frame(content)
        lower.pack(side='bottom', fill='x')
        table = ttk.Frame(content)
        self.table = table
        table.pack(fill='both', expand=True)
        columns = ('version', 'kind', 'date', 'size')
        self.tree = ttk.Treeview(table, columns=columns, show='headings', height=10, selectmode='browse', style='Firmware.Treeview')
        for col, title, width in zip(columns, ['固件版本', '类型', '更新日期', '大小'], [260, 75, 110, 75]):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, minwidth=65)
        self.tree.pack(side='left', fill='both', expand=True)
        scroll = ttk.Scrollbar(table, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind('<<TreeviewSelect>>', lambda _: self.selection_changed())
        self.empty_label = ttk.Label(table, text='', foreground='#748197', background='#ffffff',justify='center')

        buttons = ttk.Frame(lower)
        buttons.pack(fill='x', pady=(8, 6))
        self.extract_button = ttk.Button(buttons, text='下载分区', width=18, style='Accent.TButton', command=lambda: self.selected_task('extract'))
        self.extract_button.pack(side='left')
        self.part_combo = ttk.Combobox(buttons, textvariable=self.partition, values=['init_boot', 'boot'], state='readonly', width=9)
        self.part_combo.pack(side='left', padx=(10, 5))
        self.stop_button = ttk.Button(buttons, text='停止', width=5, command=self.cancel, state='disabled')
        self.stop_button.pack(side='left', padx=5)
        self.copy_button = ttk.Button(buttons, text='复制ROM链接', width=13, command=lambda: self.selected_task('link'))
        self.copy_button.pack(side='right')
        self.probe_button = ttk.Button(buttons, text='线路', width=5, command=self.probe_action)
        self.probe_button.pack(side='right', padx=(0, 6))
        destination = ttk.Frame(lower)
        destination.pack(fill='x')
        ttk.Label(destination, text='保存位置').pack(side='left', padx=(0, 10))
        self.output_entry = ttk.Entry(destination, textvariable=self.output)
        self.output_entry.pack(side='left', fill='x', expand=True)
        self.browse_button = ttk.Button(destination, text='更改', width=6, command=self.browse)
        self.browse_button.pack(side='left', padx=6)
        self.open_button = ttk.Button(destination, text='打开', width=6, command=self.open_output)
        self.open_button.pack(side='right')
        self.task_area = ttk.Frame(lower)
        self.metrics = ttk.Frame(self.task_area)
        self.metrics.pack(fill='x')
        self.display_status = tk.StringVar()
        ttk.Label(self.metrics, textvariable=self.display_status, wraplength=650,style='Muted.TLabel').pack(side='left')
        ttk.Label(self.metrics, textvariable=self.traffic, foreground='#198c80').pack(side='right')
        self.transfer_area = ttk.Frame(self.task_area)
        self.progress = ttk.Progressbar(self.transfer_area, maximum=100)
        self.progress.pack(fill='x', pady=(4, 3))
        ttk.Label(self.transfer_area, textvariable=self.download_summary, style='Muted.TLabel').pack(anchor='w')

        # The main window stays uncluttered; optional route details use friendly names.
        self.routes = tk.Toplevel(self)
        apply_window_icon(self.routes)
        self.routes.withdraw()
        self.routes.title('下载线路')
        self.routes.geometry('470x260')
        self.routes.protocol('WM_DELETE_WINDOW', self.routes.withdraw)
        route_body = ttk.Frame(self.routes, padding=18)
        route_body.pack(fill='both', expand=True)
        self.mirrors = ttk.Treeview(route_body, columns=('name', 'speed', 'status'), show='headings', height=5)
        for col, title, width in [('name', '线路', 120), ('speed', '参考速度', 150), ('status', '状态', 120)]:
            self.mirrors.heading(col, text=title)
            self.mirrors.column(col, width=width, minwidth=60)
        self.mirrors.pack(fill='both', expand=True)
        self.recheck_button = ttk.Button(route_body, text='重新检查', command=lambda: self.selected_task('probe'))
        self.recheck_button.pack(side='left', pady=(12, 0))
        ttk.Button(route_body, text='关闭', command=self.routes.withdraw).pack(side='right', pady=(12, 0))
        self.controls = [self.refresh_button, self.search_entry, self.versions_button, self.kind_combo,
                         self.firmware_entry, self.clear_button, self.probe_button, self.copy_button, self.recheck_button,
                         self.part_combo, self.extract_button, self.output_entry, self.browse_button, *self.brand_buttons]
        self.update_actions()

    def refresh_task_display(self):
        if self.destroyed:return
        quiet={'','准备就绪','请选择固件','选择手机，查看固件','机型已更新','点击“刷新固件”','请先选择手机','换个关键词试试'}
        status=self.status.get()
        busy=self.busy_display or self.process is not None
        selected=self.selected()
        if not busy and status in quiet:
            status='在网站获取链接后，切换到“直链解析”下载分区' if selected and selected.get('website_only') else ''
        self.display_status.set(status)
        if busy or status:
            self.task_area.pack(fill='x',pady=(6,0))
        else:self.task_area.pack_forget()
        if busy:self.transfer_area.pack(fill='x')
        else:self.transfer_area.pack_forget()

    def update_empty_message(self):
        if self.tree.get_children():
            self.empty_label.place_forget();return
        info=getattr(self,'info_by_code',{}).get(self.selected_code)
        if self.releases:message='没有匹配的固件'
        elif info and getattr(self,'releases_loaded',False):
            message='此机型暂无固件版本，可稍后刷新'
        else:message='选择机型，读取固件版本'
        self.empty_label.configure(text=message)
        self.empty_label.place(relx=.5,rely=.52,anchor='center')

    def arrange_brands(self, event=None):
        width = event.width if event else self.brand_bar.winfo_width()
        minimum = max(button.winfo_reqwidth() for button in self.brand_buttons) + 8
        columns = len(self.brand_buttons) if width >= minimum*len(self.brand_buttons) else 5
        if columns == self.brand_columns:
            return
        self.brand_columns = columns
        for column in range(len(self.brand_buttons)):
            self.brand_bar.columnconfigure(column, weight=1 if column < columns else 0,
                                           uniform='brands' if column < columns else '')
        for index, button in enumerate(self.brand_buttons):
            button.grid(row=index//columns, column=index%columns, sticky='ew', padx=4, pady=3)

    def append(self, text):
        # Raw diagnostics belong in a local file, not on the user-facing screen.
        try:
            path = CACHE_DIR / 'activity.log'
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > 2 * 1024 * 1024:
                path.replace(path.with_suffix('.previous.log'))
            with path.open('a', encoding='utf-8') as stream:
                stream.write(text + '\n')
        except OSError:
            pass

    def merge_models(self, models, brand):
        if brand in BRANDS[:2]:
            self.models = [row for row in self.models if row.get('provider')] + models
        else:
            self.models = [row for row in self.models if row.get('brand') != brand] + models

    def load_models(self, refresh=False):
        self.launch('models', {'refresh': refresh, 'brand': self.brand.get()})

    def select_brand(self, brand):
        if self.process is not None:
            return
        self.filter_text.set('')
        self.brand.set(brand)
        saved = self.catalog.peek('models', {'brand': brand})
        if saved:
            self.merge_models(saved['data'], brand)
            self.filter_models()
            if saved['fresh']:
                self.status.set('选择手机，查看固件')
                return
        if not saved and brand in BRANDS[:2] and any(not row.get('provider') for row in self.models):
            return
        self.load_models()

    def filter_models(self):
        groups = grouped_models(self.models, self.brand.get(), self.filter_text.get())
        self.filtered_models = [item['model'] for _, items in groups for item in items]
        self.model_count.set(f'{len(self.filtered_models)} 款')
        def descendants(parent=''):
            for child in self.device_tree.get_children(parent):
                yield child
                yield from descendants(child)
        existing = set(descendants())
        open_groups = {iid for iid in existing if self.device_tree.item(iid, 'open')}
        self.device_tree.delete(*self.device_tree.get_children())
        self.info_by_code = {}
        for number, (family, items) in enumerate(groups):
            group_id = 'family:' + self.brand.get() + ':' + family
            self.device_tree.insert('', 'end', iid=group_id, text=family,
                                    open=(group_id in open_groups or (not existing and number == 0) or bool(self.filter_text.get())), tags=('family',))
            labels = [i['label'] for i in items]
            generation_nodes = {}
            for item in items:
                code = item['codename']
                self.info_by_code[code] = item
                parent = group_id
                if len(items) > 8:
                    generation = item['generation']
                    if generation not in generation_nodes:
                        generation_id = group_id + ':' + str(generation)
                        prefix = {'数字系列': self.brand.get()+' ', 'K 系列': 'K', 'Note 系列': 'Note ',
                                  'Turbo 系列': 'Turbo ', 'Civi 系列': 'Civi '}.get(family, '')
                        self.device_tree.insert(group_id, 'end', iid=generation_id, text=prefix+str(generation),
                                                open=(generation_id in open_groups or bool(self.filter_text.get())))
                        generation_nodes[generation] = generation_id
                    parent = generation_nodes[generation]
                label = item['label'].removeprefix(self.brand.get()+' ')
                if labels.count(label) > 1:
                    label += ' · ' + code
                self.device_tree.insert(parent, 'end', iid='phone:' + code, text=label)
        for button, brand in zip(self.brand_buttons, BRANDS):
            button.configure(style='Accent.TButton' if brand == self.brand.get() else 'TButton')
        code = self.selected_code if self.selected_code in self.info_by_code else next(iter(self.info_by_code), None)
        self.choose_model(code)
        if code:
            self.device_tree.selection_set('phone:' + code)
            self.device_tree.see('phone:' + code)
            self.after_idle(self.reveal_selected_model)

    def reveal_selected_model(self):
        if not self.destroyed and self.selected_code and self.device_tree.exists('phone:' + self.selected_code):
            self.device_tree.yview_moveto(0)
            self.device_tree.see('phone:' + self.selected_code)

    def choose_model(self, code):
        changed = code != self.selected_code
        self.selected_code = code
        info = self.info_by_code.get(code)
        self.model_text.set(info['model']['name'] if info else '')
        self.model_title.set(info['label'] if info else '未找到手机')
        self.region_text.set(SOURCES.get(info['model'].get('provider'),'国行') if info else '')
        if changed:
            self.releases_loaded = False
            self.releases = []
            self.package = None
            self.tree.delete(*self.tree.get_children())
            self.mirrors.delete(*self.mirrors.get_children())
            self.firmware_query.set('')
            self.filename_text.set('')
            self.count_text.set('')
            self.status.set('点击“刷新固件”' if code else '换个关键词试试')
            self.current_output = None
            saved = self.catalog.peek('releases', info['model']) if info else None
            if saved:
                self.show_releases(saved['data'])
                self.status.set('请选择固件' if saved['fresh'] else '显示已保存固件')
        self.update_actions()
        self.update_empty_message()
        self.refresh_task_display()
        return changed

    def device_selected(self, event=None):
        if self.process is not None:
            return
        selected = self.device_tree.selection()
        if not selected or not selected[0].startswith('phone:'):
            return
        if self.choose_model(selected[0][6:]):
            self.load_releases()

    def load_selected_device(self, event=None):
        selected = self.device_tree.selection()
        if selected and selected[0].startswith('phone:') and not self.releases:
            self.load_releases()

    def load_releases(self, refresh=False):
        if self.process is not None:
            return
        info = getattr(self, 'info_by_code', {}).get(self.selected_code)
        if not info:
            self.status.set('请先选择手机')
            return
        saved = self.catalog.peek('releases', info['model'])
        if saved:
            self.show_releases(saved['data'])
            self.status.set('请选择固件' if saved['fresh'] else '显示已保存固件')
            if saved['fresh'] and not refresh:
                return
        self.launch('releases', {'model': info['model'], 'refresh': refresh})

    def show_releases(self, releases):
        # Preserve selection by actual firmware identity, never by the old row number.
        previous = self.selected()
        self.releases_loaded = True
        self.releases = releases
        self.tree.selection_remove(*self.tree.selection())
        self.render_releases()
        if previous:
            for i, release in enumerate(releases):
                if all(release.get(k) == previous.get(k) for k in ('kind', 'filename', 'version')) and self.tree.exists(str(i)):
                    self.tree.selection_set(str(i))
                    self.selection_changed()
                    break

    def render_releases(self):
        selected = self.tree.selection()
        previous = selected[0] if selected else None
        self.tree.delete(*self.tree.get_children())
        self.package = None
        latest = {}
        for index, release in enumerate(self.releases):
            latest.setdefault(release['kind'], index)
        for index, release in enumerate(self.releases):
            if self.kind.get().startswith('卡刷') and release['kind'] != 'recovery':
                continue
            if self.kind.get().startswith('线刷') and release['kind'] != 'fastboot':
                continue
            if not matches_firmware(release, self.firmware_query.get()):
                continue
            title = release['version']
            source_region=release.get('source_region','')
            if source_region and source_region.casefold() not in title.casefold():title+=' · '+source_region
            if release.get('channel') == '开发版/内测版':
                title += ' · 内测'
            if latest[release['kind']] == index:
                title += '  最新'
            self.tree.insert('', 'end', iid=str(index), values=(title,
                '卡刷包' if release['kind'] == 'recovery' else '线刷包', release['date'], release['size_label']))
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(previous if previous in children else children[0])
        self.count_text.set(f'{len(children)} 个固件' if self.releases else '')
        self.update_empty_message()
        self.selection_changed()

    def selected(self):
        selection = self.tree.selection()
        return self.releases[int(selection[0])] if selection else None

    def selection_changed(self):
        if self.process is None:
            self.mirrors.delete(*self.mirrors.get_children())
            self.package = None
            selected = self.selected()
            key=self.release_key(selected)
            if key != self.status_selection:
                self.status_selection=key
                self.status.set('请选择固件')
                self.download_summary.set('准备就绪')
                self.traffic.set('')
            self.filename_text.set(selected['filename'] if selected else '')
            self.restore_routes(selected)
            self.update_actions()
            hint='在网站获取链接后，切换到“直链解析”下载分区'
            if selected and selected.get('website_only'):
                self.download_summary.set(hint)
            elif self.download_summary.get()==hint:
                self.download_summary.set('准备就绪')
            self.refresh_task_display()

    def update_actions(self):
        if self.process is not None:
            return
        selected = self.selected()
        for button in (self.copy_button, self.probe_button, self.recheck_button):
            button.configure(state='normal' if selected else 'disabled')
        website_only = selected and selected.get('website_only')
        self.copy_button.configure(text='打开网站' if website_only else '复制ROM链接')
        if website_only:
            self.probe_button.configure(state='disabled')
            self.recheck_button.configure(state='disabled')
        can_extract = selected and selected['kind'] == 'recovery' and not website_only
        self.extract_button.configure(state='normal' if can_extract else 'disabled')
        choices=self.partition_options.get(self.release_key(selected), ('init_boot','boot'))
        self.part_combo.configure(values=choices, state='readonly' if can_extract and choices else 'disabled')
        if choices and self.partition.get() not in choices:self.partition.set(choices[0])
        if not choices:self.extract_button.configure(state='disabled')

    @staticmethod
    def release_key(release):
        return tuple((release or {}).get(k) for k in ('codename','version','filename','kind'))

    def restore_routes(self, release):
        self.routes_cached = False
        saved = self.catalog.peek('package', release, stale=False) if release else None
        if not saved:
            return
        self.handle({'event': 'package', 'data': saved['data']})
        probes = ProbeCache(SourceHealth(), self.package.get('request_headers'))
        for url in self.package['mirrors']:
            result = probes.get(url)
            if result:
                self.handle({'event': 'mirror', **result, 'status': '可用', 'cached': True})
                self.routes_cached = True

    def probe_action(self):
        self.routes.deiconify()
        self.routes.lift()
        if self.process is not None:
            return
        self.mirrors.delete(*self.mirrors.get_children())
        self.restore_routes(self.selected())
        if not self.routes_cached:
            self.selected_task('probe')

    def selected_task(self, action):
        if self.process is not None:
            return
        release = self.selected()
        if not release:
            self.status.set('请选择固件')
            return
        if release.get('website_only'):
            if action == 'link':
                try:
                    opened = webbrowser.open(OPUS_BASE + '/')
                    self.status.set('在网站复制链接后，切换到“直链解析”' if opened else '未能打开浏览器，请手动打开 OPUSROM')
                except OSError:
                    self.status.set('未能打开浏览器，请手动打开 OPUSROM')
            else:
                self.status.set('此来源需先在网站获取链接，再使用直链解析')
            return
        if action in ('link', 'probe'):
            self.launch(action, {'release': release})
            return
        if action != 'extract':
            self.status.set('不支持的操作')
            return
        if release['kind'] != 'recovery':
            self.status.set('下载分区请选择卡刷包')
            return
        if not self.output.get().strip():
            self.status.set('请选择保存位置')
            return
        partition = self.partition.get()
        folder = firmware_folder(self.output.get(), release.get('model') or release['codename'], release['version'])
        self.current_output = folder
        self.launch(action, {'release': release, 'output': str(folder), 'partition': partition, 'budget': 256})

    def set_busy(self, busy):
        self.busy_display=busy
        for control in self.controls:
            control.configure(state='disabled' if busy else ('readonly' if isinstance(control, ttk.Combobox) else 'normal'))
        self.stop_button.configure(state='normal' if busy else 'disabled')
        self.tree.configure(selectmode='none' if busy else 'browse')
        self.device_tree.configure(selectmode='none' if busy else 'browse')
        if not busy:
            self.update_actions()
        self.refresh_task_display()

    def launch(self, action, data):
        if self.process is not None:
            return
        try:
            jobs = CACHE_DIR / 'jobs'
            jobs.mkdir(parents=True, exist_ok=True)
            self.task_file = jobs / f'{time.time_ns()}.json'
            self.task_file.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            args = worker_command('xiaomi_worker', action, '--input', str(self.task_file))
            self.process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                encoding='utf-8', errors='replace', cwd=ROOT, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        except (OSError, ValueError) as exc:
            self.status.set('暂时无法开始，请重试')
            self.append(str(exc))
            return
        self.action = action
        self.using_saved_data = False
        self.cancelled = False
        self.failure = None
        self.result = None
        self.set_busy(True)
        self.progress.configure(mode='indeterminate', value=0)
        self.progress.start(12)
        self.status.set({'models': '正在更新机型…', 'releases': '正在查找固件…', 'probe': '正在检查线路…',
                         'link': '正在获取直链…', 'extract': '正在准备镜像…'}.get(action, '正在处理…'))
        self.traffic.set('')
        self.meter.reset()
        self.transfer_total = 0
        self.download_summary.set('正在准备…')
        if action in ('probe', 'link', 'extract'):
            self.mirrors.delete(*self.mirrors.get_children())
        threading.Thread(target=self.read_worker, args=(self.process,), daemon=True).start()

    def read_worker(self, process):
        try:
            with process.stdout:
                for line in process.stdout:
                    try:
                        value = json.loads(line)
                        if not isinstance(value, dict) or 'event' not in value:
                            raise ValueError()
                    except (ValueError, TypeError):
                        value = {'event': 'log', 'message': line.rstrip()}
                    self.events.put(value)
        finally:
            self.events.put({'event': 'exit', 'code': process.wait()})

    def handle(self, event):
        kind, message = event['event'], event.get('message', '')
        if message:
            self.append(message)
            if '过期缓存' in message:
                self.using_saved_data = True
                self.status.set('网络暂不可用，显示已保存列表')
        if kind == 'models':
            self.download_summary.set('准备就绪')
            self.releases_loaded = False
            self.releases = []
            self.tree.delete(*self.tree.get_children())
            self.mirrors.delete(*self.mirrors.get_children())
            self.merge_models(event['data'], event.get('brand') or self.brand.get())
            self.filter_models()
            path = CACHE_DIR / 'phones.json'
            try:
                atomic_json(path, [row for row in self.models if not row.get('provider')])
            except OSError as exc:
                self.append(str(exc))
            self.status.set('显示已保存机型' if self.using_saved_data else '机型已更新')
        elif kind == 'releases':
            self.download_summary.set('准备就绪')
            self.show_releases(event['data'])
            self.status.set('显示已保存固件' if self.using_saved_data or event.get('cache', {}).get('stale') else '请选择固件')
        elif kind == 'package':
            self.package = event['data']
            self.filename_text.set(self.package['filename'])
            self.mirrors.delete(*self.mirrors.get_children())
            for index, url in enumerate(self.package['mirrors'], 1):
                self.mirrors.insert('', 'end', iid=url, values=(f'线路 {index}', '—', '备用'))
        elif kind == 'mirror':
            url = event['url']
            if not self.mirrors.exists(url):
                self.mirrors.insert('', 'end', iid=url, values=(f'线路 {len(self.mirrors.get_children())+1}', '—', '检查中'))
            name = self.mirrors.item(url, 'values')[0]
            state = {'可用': '可用', '暂停': '已暂停'}.get(event['status'], '暂不可用')
            speed = f'{event["speed"]/1000000:.2f} MB/s' if event.get('speed') else '—'
            self.mirrors.item(url, values=(name, speed, state))
        elif kind == 'ranked':
            self.status.set('已选好下载线路')
            self.download_summary.set('线路检查完成')
        elif kind == 'phase':
            self.status.set('正在选择下载线路…' if '探测' in message else '正在准备…')
        elif kind == 'engine':
            self.engine_directory=event.get('directory')
            self.download_summary.set('正在连接…')
        elif kind == 'download':
            self.transfer_total=event['total']
            self.progress.stop()
            self.progress.configure(mode='determinate',value=100*event['completed']/event['total'] if event['total'] else 0)
            self.status.set('正在下载 ' + self.partition.get())
            self.download_summary.set(download_text(event))
            self.traffic.set(f'{event["downloaded"]/1048576:.1f} MiB')
        elif kind == 'unavailable':
            self.partition_options[self.release_key(self.selected())]=tuple(event['available'])
            self.status.set(message)
            self.download_summary.set('未开始分区下载 · 请选择现有分区')
        elif kind == 'progress':
            self.progress.stop()
            self.progress.configure(mode='determinate', value=100 if self.transfer_total else event['value'])
            self.status.set('正在保存…' if event['value'] >= 95 else '正在校验与还原…' if event['value'] >= 90 else '正在下载分区…')
            if 'downloaded' in event:
                text = f'{event["downloaded"]/1000000:.1f} MB'
                if event.get('speed'):
                    text += f'  ·  {event["speed"]/1000000:.1f} MB/s'
                self.traffic.set(text)
        elif kind == 'transfer':
            self.traffic.set(f'{event["downloaded"]/1048576:.1f} MiB')
            self.download_summary.set(self.meter.text(event['downloaded']))
        elif kind == 'link':
            if self.cancelled:
                return
            try:
                if not self.package or event['url'] not in self.package['mirrors'] or event['filename'] != self.package['filename']:
                    raise ValueError('复制链接与所选固件不一致')
                self.clipboard_clear()
                self.clipboard_append(event['url'])
                self.update_idletasks()
            except (tk.TclError, ValueError, KeyError) as exc:
                self.failure = '复制失败，请重试'
                self.append(str(exc))
                self.status.set(self.failure)
            else:
                self.result = event
                self.status.set('直链已复制')
                self.download_summary.set('ROM 链接已复制')
        elif kind == 'done':
            self.result = event
            self.status.set('已完成，可打开保存位置')
            self.traffic.set(f'{event["downloaded"]/1048576:.1f} MiB')
            self.download_summary.set(f'镜像 {event["size"]/1048576:.1f} MiB · 已接收 {event["downloaded"]/1048576:.1f} MiB · 校验通过')
            self.append('SHA-256：' + event['sha256'])
        elif kind == 'error':
            self.failure = message
        elif kind == 'exit':
            if self.kill_timer:
                self.after_cancel(self.kill_timer)
                self.kill_timer = None
            self.process = None
            self.progress.stop()
            self.set_busy(False)
            self.progress.configure(mode='determinate', value=100 if self.result and event['code'] == 0 else 0)
            if self.cancelled:
                self.status.set('已停止，可稍后继续')
                self.download_summary.set('下载已停止')
            elif event['code'] != 0 or self.failure:
                self.download_summary.set('未完成 · 可重新尝试')
                self.status.set(self.failure if self.failure == '复制失败，请重试' else friendly_error(self.failure or ''))
                self.append(self.failure or f'退出码 {event["code"]}')
                if self.action == 'releases' and self.releases:
                    self.status.set('更新未完成，显示已保存固件')
            if self.engine_directory:
                try:cleanup_job(self.engine_directory)
                except (OSError, ValueError) as exc:self.append(str(exc))
                self.engine_directory=None
            if self.task_file and self.task_file.exists():
                self.task_file.unlink()

    def poll(self):
        if self.destroyed:
            return
        for _ in range(150):
            try:
                self.handle(self.events.get_nowait())
            except queue.Empty:
                break
        self.timer = self.after(80, self.poll)

    def cancel(self):
        process = self.process
        if process is None or process.poll() is not None:
            return
        self.cancelled = True
        self.status.set('正在停止…')
        self.stop_button.configure(state='disabled')
        stop_process(process)
        def force():
            if process.poll() is None:
                process.kill()
        self.kill_timer = self.after(2000, force)

    def dispose(self):
        self.destroyed = True
        self.after_cancel(self.timer)
        self.routes.destroy()

    def browse(self):
        path = filedialog.askdirectory(parent=self, initialdir=self.output.get() or str(ROOT))
        if path:
            self.output.set(path)

    def open_output(self):
        path = self.current_output if getattr(self, 'current_output', None) else Path(self.output.get())
        path = path.expanduser().resolve()
        try:
            path.mkdir(parents=True, exist_ok=True)
            if os.name == 'nt':
                os.startfile(str(path))
            else:
                subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(path)])
        except OSError as exc:
            self.append(str(exc))
            self.status.set('无法打开保存位置')
