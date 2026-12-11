import contextlib
import io
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from app import App
from updates import Preferences
import extractor
from test_extractor import fixture, transport


class CleanOutputTests(unittest.TestCase):
    def test_old_record_does_not_block_download_or_get_overwritten(self):
        for organized in (False, True):
            with self.subTest(organized=organized), tempfile.TemporaryDirectory() as directory:
                archive, image = fixture()
                with patch.object(extractor.urllib.request, 'urlopen', transport(archive)), contextlib.redirect_stdout(io.StringIO()):
                    extractor.extract('https://fixture.invalid/rom.zip', directory, organized=organized)
                    output = next(Path(directory).rglob('init_boot.img'))
                    self.assertEqual(list(output.parent.iterdir()), [output])
                    output.unlink()
                    old_record = output.with_name('init_boot.extraction.json')
                    old_record.write_text('old record', encoding='utf-8')
                    extractor.extract('https://fixture.invalid/rom.zip', directory, organized=organized)
                    self.assertEqual(output.read_bytes(), image)
                    self.assertEqual(old_record.read_text(encoding='utf-8'), 'old record')
                    self.assertEqual(set(output.parent.iterdir()), {output, old_record})
                    with self.assertRaises(FileExistsError):
                        extractor.extract('https://fixture.invalid/rom.zip', directory, organized=organized)


class ConciseDialogTests(unittest.TestCase):
    def test_announcements_have_no_narration_and_ack_still_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            root = tk.Tk()
            root.withdraw()
            app = App(root)
            service = app.services
            service.preferences = Preferences(Path(directory)/'preferences.json')
            def text(widget):
                values = [str(widget.cget('text'))] if 'text' in widget.keys() else []
                if isinstance(widget, tk.Text): values.append(widget.get('1.0', 'end'))
                for child in widget.winfo_children(): values.extend(text(child))
                return values
            try:
                service.show_version_notes()
                content = '\n'.join(text(service.welcome))
                self.assertNotIn('每个版本', content)
                self.assertNotIn('仅提示一次', content)
                self.assertIn('我知道了', content)
                service.ack_button.invoke()
                service.show_version_notes()
                self.assertIsNone(service.welcome)
                service.show_about()
                self.assertNotIn('每个版本', '\n'.join(text(service.welcome)))
                self.assertEqual(app.info_text.get(), '')
                self.assertEqual(app.status.get(), '')
                self.assertEqual(app.download_summary.get(), '')
            finally:
                app.on_close()


if __name__ == '__main__': unittest.main()
