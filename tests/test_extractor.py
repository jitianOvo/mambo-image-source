import bz2
import contextlib
import hashlib
import io
import lzma
import re
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import extractor as module


def varint(n):
    out = bytearray()
    while n >= 128:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def field(n, value):
    if isinstance(value, int):
        return varint(n << 3) + varint(value)
    return varint((n << 3) | 2) + varint(len(value)) + value


def fixture(kind=8, bad_hash=False, name=b'init_boot', compressed=False, bad_blob=False):
    block = b'ANDROID!' + bytes(4088)
    image = block + bytes(4096)
    if kind == 14:
        import zstandard
        blob = zstandard.ZstdCompressor().compress(block)
    else:
        blob = block if kind == 0 else bz2.compress(block) if kind == 1 else lzma.compress(block)
    extent = field(1, 0) + field(2, 1)
    op = field(1, kind) + field(2, 0) + field(3, len(blob)) + field(6, extent)
    op += field(8, bytes(32) if bad_blob else hashlib.sha256(blob).digest())
    zero = field(1, 6) + field(6, field(1, 1) + field(2, 1))
    info = field(1, len(image)) + field(2, bytes(32) if bad_hash else hashlib.sha256(image).digest())
    part = field(1, name) + field(7, info) + field(8, op) + field(8, zero)
    manifest = field(3, 4096) + field(13, part)
    payload = struct.pack('>4sQQI', b'CrAU', 2, len(manifest), 0) + manifest + blob
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        # HTTP fixtures must serve immutable bytes across requests and mirrors.
        archive.writestr(zipfile.ZipInfo('unneeded.bin', (2020, 1, 1, 0, 0, 0)), bytes(2 * 1024 * 1024))
        archive.writestr(zipfile.ZipInfo('payload.bin', (2020, 1, 1, 0, 0, 0)), payload, compress_type=zipfile.ZIP_DEFLATED if compressed else zipfile.ZIP_STORED)
    return out.getvalue(), image


class FakeResponse(io.BytesIO):
    def __init__(self, data, status, headers):
        super().__init__(data)
        self.status, self.headers = status, headers


def transport(archive, ignore_range=False):
    def open_url(req, timeout):
        if ignore_range:
            return FakeResponse(archive, 200, {})
        start, end = map(int, re.fullmatch(r'bytes=(\d+)-(\d+)', req.get_header('Range')).groups())
        return FakeResponse(archive[start:end + 1], 206,
                            {'Content-Range': f'bytes {start}-{end}/{len(archive)}', 'ETag': 'fixture-v1'})
    return open_url


class Tests(unittest.TestCase):
    def test_fixture_is_immutable_across_clock_ticks(self):
        with patch('zipfile.time.localtime',return_value=(2026,12,11,0,0,0,0,0,0)):
            first=fixture()[0]
        with patch('zipfile.time.localtime',return_value=(2026,12,11,0,0,2,0,0,0)):
            second=fixture()[0]
        self.assertEqual(first,second)

    def run_fixture(self, archive, directory, partition='init_boot', **kwargs):
        with patch.object(module.urllib.request, 'urlopen', transport(archive, **kwargs)), contextlib.redirect_stdout(io.StringIO()):
            return module.extract('https://fixture.invalid/rom.zip', directory, partition=partition)

    def test_replace_bzip2_xz_and_zero(self):
        for kind in (0, 1, 8):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                archive, image = fixture(kind)
                report = self.run_fixture(archive, directory)
                self.assertEqual((Path(directory) / 'init_boot.img').read_bytes(), image)
                self.assertLess(report['downloaded_response_body_bytes'], len(archive) // 2)
                self.assertTrue(report['payload_partition_hash_verified'])
                self.assertEqual({p.name for p in Path(directory).iterdir()}, {'init_boot.img'})
                with self.assertRaises(FileExistsError):
                    self.run_fixture(archive, directory)

    def test_errors_leave_no_image(self):
        cases = [({'bad_hash': True}, 'Partition SHA-256'),
                 ({'bad_blob': True}, 'Operation SHA-256'),
                 ({'name': b'boot'}, 'Expected exactly one'),
                 ({'compressed': True}, 'stored uncompressed')]
        for options, error in cases:
            with self.subTest(options=options), tempfile.TemporaryDirectory() as directory:
                archive, _ = fixture(**options)
                with self.assertRaisesRegex(ValueError, error):
                    self.run_fixture(archive, directory)
                self.assertFalse((Path(directory) / 'init_boot.img').exists())

    def test_range_required(self):
        archive, _ = fixture()
        with tempfile.TemporaryDirectory() as directory, self.assertRaisesRegex(ValueError, 'honor Range'):
            self.run_fixture(archive, directory, ignore_range=True)

    def test_budget(self):
        archive, _ = fixture()
        with patch.object(module.urllib.request, 'urlopen', transport(archive)), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(ValueError, 'budget exceeded'):
                module.Remote('https://fixture.invalid/rom.zip', budget=100)

    def test_boot_partition(self):
        archive, image = fixture(name=b'boot')
        with tempfile.TemporaryDirectory() as directory:
            report = self.run_fixture(archive, directory, partition='boot')
            self.assertEqual(report['partition'], 'boot')
            self.assertEqual((Path(directory) / 'boot.img').read_bytes(), image)
            self.assertEqual({p.name for p in Path(directory).iterdir()}, {'boot.img'})
            self.assertFalse((Path(directory) / 'init_boot.img').exists())

    def test_two_partitions_same_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            for partition in ('boot', 'init_boot'):
                archive, image = fixture(name=partition.encode())
                self.run_fixture(archive, directory, partition=partition)
                self.assertEqual((Path(directory) / f'{partition}.img').read_bytes(), image)

    def test_invalid_partition_and_url(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                module.extract('https://fixture.invalid/rom.zip', directory, partition='../bad')
            with self.assertRaises(ValueError):
                module.extract('file:///local.zip', directory)

    def test_json_event_contract(self):
        archive, _ = fixture()
        events = []
        with tempfile.TemporaryDirectory() as directory, patch.object(module.urllib.request, 'urlopen', transport(archive)):
            module.extract('https://fixture.invalid/rom.zip', directory,
                           notify=lambda event, **values: events.append({'event': event, **values}))
        self.assertEqual(events[-1]['event'], 'done')
        self.assertEqual(events[-1]['value'], 100)
        self.assertTrue(any(e['event'] == 'transfer' for e in events))


if __name__ == '__main__':
    unittest.main()
