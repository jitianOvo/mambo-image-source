"""Frosted light palette over the MIT-licensed Sun Valley ttk widgets."""
import os
import ctypes
import tkinter as tk
from tkinter import ttk
import sv_ttk
from app_info import VERSION

BACKGROUND='#eef2fa'
INK='#23314d'


def apply_theme(root):
    sv_ttk.set_theme('light',root)
    # Let Sun Valley apply its Tk palette before creating our widgets; otherwise
    # its queued ThemeChanged event paints explicit white patches on ttk labels.
    root.update()
    # This app has a fixed palette. The upstream root binding otherwise calls
    # tk_setPalette again when styles are created, overriding ttk widget colors.
    binding=root.bind_class(root.winfo_class(),'<<ThemeChanged>>') or ''
    root.bind_class(root.winfo_class(),'<<ThemeChanged>>',binding.replace('configure_colors',''))
    root.option_add('*TLabel.background','')
    root.option_add('*TLabel.foreground','')
    style=ttk.Style(root)
    style.configure('.',font=('Microsoft YaHei UI',10),background=BACKGROUND,foreground=INK)
    style.configure('TFrame',background=BACKGROUND)
    style.configure('TLabel',background=BACKGROUND)
    style.configure('Card.TFrame',background='#ffffff')
    style.configure('Card.TLabel',background='#ffffff')
    style.configure('Muted.TLabel',foreground='#69778f')
    style.configure('Status.TLabel',font=('Microsoft YaHei UI',11,'bold'),foreground='#274a83')
    style.configure('TButton',padding=(12,7),font=('Microsoft YaHei UI',10))
    style.configure('Accent.TButton',padding=(16,9),font=('Microsoft YaHei UI',10,'bold'))
    style.configure('TCombobox',padding=(8,6),arrowsize=16)
    style.configure('TEntry',padding=(8,7))
    style.configure('TRadiobutton',background='#ffffff',padding=8)
    style.configure('Horizontal.TProgressbar',thickness=7)
    style.configure('Treeview',background='#ffffff',fieldbackground='#ffffff',borderwidth=0,rowheight=32)
    style.configure('Devices.Treeview',rowheight=31)
    style.configure('Firmware.Treeview',rowheight=37)
    style.configure('Treeview.Heading',font=('Microsoft YaHei UI',9),padding=(8,9))
    style.layout('Treeview.Heading',[('Treeheading.padding',{'sticky':'nswe','children':[
        ('Treeheading.text',{'sticky':'we'})]})])
    style.map('Treeview',background=[('selected','#e4edff')],foreground=[('selected','#254f9e')])
    style.configure('TNotebook',borderwidth=0,background=BACKGROUND)
    style.element_create('Glass.Notebook.client','from','clam','Notebook.client')
    style.layout('TNotebook',[('Glass.Notebook.client',{'sticky':'nswe'})])
    style.configure('TNotebook.Tab',padding=(22,10))
    # Remove focus-ring elements, not keyboard focus or Tab navigation.
    def without_focus(layout):
        result=[]
        for name,options in layout:
            options=dict(options)
            children=without_focus(options.pop('children',[]))
            if 'focus' in name.casefold():result.extend(children);continue
            if children:options['children']=children
            result.append((name,options))
        return result
    for name in ('TButton','Accent.TButton','TRadiobutton','TCheckbutton','TNotebook.Tab'):
        style.layout(name,without_focus(style.layout(name)))
        style.configure(name,focuscolor='',focusthickness=0)
    root.option_add('*TCombobox*Listbox.background','#ffffff')
    root.option_add('*TCombobox*Listbox.foreground',INK)
    root.option_add('*TCombobox*Listbox.selectBackground','#e4edff')
    root.option_add('*TCombobox*Listbox.selectForeground','#254f9e')
    root.option_add('*TCombobox*Listbox.relief','flat')
    root.configure(bg=BACKGROUND)
    return style


def mica_titlebar(root):
    """Use the supported Windows 11 backdrop; opaque content keeps text crisp."""
    if os.name!='nt':return False
    try:
        root.update_idletasks()
        user=ctypes.windll.user32
        user.GetParent.argtypes=[ctypes.c_void_p];user.GetParent.restype=ctypes.c_void_p
        hwnd=user.GetParent(root.winfo_id())
        dwm=ctypes.windll.dwmapi.DwmSetWindowAttribute
        dwm.argtypes=[ctypes.c_void_p,ctypes.c_uint,ctypes.c_void_p,ctypes.c_uint]
        backdrop=ctypes.c_int(2)
        corners=ctypes.c_int(2)
        dwm(hwnd,33,ctypes.byref(corners),ctypes.sizeof(corners))
        return dwm(hwnd,38,ctypes.byref(backdrop),ctypes.sizeof(backdrop))==0
    except (OSError,AttributeError):return False


def hero(parent,image):
    canvas=tk.Canvas(parent,height=88,highlightthickness=0,bd=0,bg=BACKGROUND)
    canvas.pack(fill='x')
    def paint(event):
        canvas.delete('all')
        for y in range(88):
            t=y/87
            color='#%02x%02x%02x'%tuple(round(a+(b-a)*t) for a,b in zip((251,253,255),(224,234,251)))
            canvas.create_line(0,y,event.width,y,fill=color)
        canvas.create_line(0,87,event.width,87,fill='#ffffff')
        canvas.create_image(56,44,image=image)
        canvas.create_text(112,31,text='曼波镜像源',anchor='w',fill=INK,font=('Microsoft YaHei UI',22,'bold'))
        canvas.create_text(114,61,text='固件随手找 · 镜像轻松取',anchor='w',fill='#697d9e',font=('Microsoft YaHei UI',10))
        canvas.create_text(event.width-28,43,text=VERSION,anchor='e',fill='#6884ac',font=('Segoe UI',12))
    canvas.bind('<Configure>',paint)
    return canvas
