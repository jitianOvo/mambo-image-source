import ctypes
import os
import struct
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

from app_icons import APP_ID, ASSETS, apply_window_icon, set_app_id


class IconTests(unittest.TestCase):
    def test_ico_contains_small_large_and_high_dpi_sizes(self):
        data = (ASSETS/'icon.ico').read_bytes()
        reserved, kind, count = struct.unpack_from('<HHH', data)
        self.assertEqual((reserved, kind), (0, 1))
        sizes = set()
        for index in range(count):
            width, height, _, _, _, _, length, offset = struct.unpack_from('<BBBBHHII', data, 6+16*index)
            sizes.add((width or 256, height or 256))
            self.assertLessEqual(offset+length, len(data))
            self.assertGreater(length, 0)
        self.assertEqual(sizes, {(n,n) for n in (16,20,24,32,40,48,64,128,256)})

    def test_main_sets_identity_before_window_creation(self):
        from app import main
        events = []
        root = Mock()
        with patch('app.set_app_id', side_effect=lambda: events.append('identity')), \
             patch('app.tk.Tk', side_effect=lambda: (events.append('window') or root)), \
             patch('app.App') as app:
            main()
        self.assertEqual(events, ['identity','window'])
        app.assert_called_once_with(root)
        root.mainloop.assert_called_once()

    @unittest.skipUnless(os.name=='nt', 'Windows native icon and taskbar identity')
    def test_windows_identity_and_native_small_large_icons(self):
        from ctypes import wintypes
        set_app_id()
        shell = ctypes.WinDLL('shell32')
        getter = shell.GetCurrentProcessExplicitAppUserModelID
        getter.argtypes = [ctypes.POINTER(ctypes.c_wchar_p)]
        getter.restype = ctypes.c_long
        value = ctypes.c_wchar_p()
        self.assertEqual(getter(ctypes.byref(value)), 0)
        try:
            self.assertEqual(value.value, APP_ID)
        finally:
            free = ctypes.WinDLL('ole32').CoTaskMemFree
            free.argtypes = [ctypes.c_void_p]
            free(value)
        root = tk.Tk()
        root.withdraw()
        try:
            apply_window_icon(root)
            child = tk.Toplevel(root)
            child.withdraw()
            apply_window_icon(child)
            root.update_idletasks()
            send = ctypes.WinDLL('user32').SendMessageW
            send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            send.restype = ctypes.c_ssize_t
            for window in (root, child):
                hwnd = int(window.frame(), 0)
                for size in (0, 1):  # ICON_SMALL / ICON_BIG on main and route windows.
                    self.assertNotEqual(send(hwnd, 0x007F, size, 0), 0)
        finally:
            root.destroy()


if __name__ == '__main__':
    unittest.main()
