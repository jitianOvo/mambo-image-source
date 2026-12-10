"""Bounded optional Zstandard support for Android REPLACE_ZSTD (14)."""

MAX_WINDOW = 128 * 1024 * 1024


def backend():
    try:
        import zstandard
        return zstandard
    except (ImportError, OSError) as exc:
        raise ValueError('缺少 Zstandard 解码组件，请安装 requirements.txt 中的依赖') from exc


def available():
    try:
        backend()
        return True
    except ValueError:
        return False


def decompress(blob, maximum):
    if not 0 < maximum <= 256 * 1024 * 1024:
        raise ValueError('Invalid Zstandard output limit')
    zstd = backend()
    try:
        declared = zstd.frame_content_size(blob)
        frame = zstd.get_frame_parameters(blob)
        if declared >= 0 and declared > maximum:
            raise ValueError('Zstandard operation larger than destination extents')
        if frame.window_size > MAX_WINDOW:
            raise ValueError('Zstandard window exceeds memory limit')
        data = zstd.ZstdDecompressor(max_window_size=MAX_WINDOW // 1024).decompress(
            blob, max_output_size=maximum, allow_extra_data=False)
    except zstd.ZstdError as exc:
        raise ValueError('Invalid or oversized Zstandard operation') from exc
    if len(data) > maximum:
        raise ValueError('Zstandard operation larger than destination extents')
    return data
