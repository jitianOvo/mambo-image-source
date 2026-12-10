"""Application identity and bundled icons; no runtime image dependencies."""
import os
from pathlib import Path
import tkinter as tk

ASSETS = Path(__file__).resolve().parent / 'assets'
APP_ID = 'Mambo.ImageSource'


def set_app_id():
    # Set before creating the first HWND so Windows does not group us as Python.
    if os.name == 'nt':
        import ctypes
        shell32 = ctypes.WinDLL('shell32', use_last_error=True)
        setter = shell32.SetCurrentProcessExplicitAppUserModelID
        setter.argtypes = [ctypes.c_wchar_p]
        setter.restype = ctypes.c_long
        result = setter(APP_ID)
        if result < 0:
            raise OSError(f'Cannot set application identity: HRESULT {result & 0xffffffff:08X}')


def apply_window_icon(root):
    if os.name == 'nt':
        icon = str(ASSETS / 'icon.ico')
        root.iconbitmap(default=icon)
        root.iconbitmap(icon)
    else:
        root._mambo_icon = tk.PhotoImage(master=root, file=str(ASSETS / 'icon.png'))
        root.iconphoto(True, root._mambo_icon)
