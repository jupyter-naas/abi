"""Pictures the gallery draws itself, as PNG data URIs: no stock photo, no file.

- ``landscape()``: a calm gradient landscape, sky and three ridges in slate tones;
- ``light_busy()``: a light picture full of small pale shapes, close to the worst case
  for text set in white over a scrim.

Plain Python (zlib and struct): a few hundred milliseconds, cached.
"""

from __future__ import annotations

import base64
import math
import struct
import zlib
from functools import lru_cache

Pixel = tuple[int, int, int]
WIDTH, HEIGHT = 800, 450


def _png(width: int, height: int, rows: list[bytes]) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = b"".join(b"\x00" + row for row in rows)
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _data_uri(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode()


def _mix(a: Pixel, b: Pixel, t: float) -> Pixel:
    t = max(0.0, min(1.0, t))
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


@lru_cache(maxsize=1)
def landscape() -> str:
    sky_top, sky_low = (126, 148, 172), (226, 230, 232)
    ridges = [
        ((150, 160, 170), 0.52, 0.06, 2.1, 0.4),
        ((104, 116, 128), 0.64, 0.07, 3.3, 1.7),
        ((62, 72, 84), 0.78, 0.05, 1.6, 2.9),
    ]
    sun = (0.72 * WIDTH, 0.30 * HEIGHT, 0.075 * WIDTH)
    # Each ridge's height, once per column.
    tops = [
        [
            HEIGHT
            * (
                base
                - height * math.sin(x / WIDTH * math.pi * frequency + phase)
                - height * 0.4 * math.sin(x / WIDTH * math.pi * frequency * 3.1 + phase)
            )
            for x in range(WIDTH)
        ]
        for _, base, height, frequency, phase in ridges
    ]
    rows = []
    for y in range(HEIGHT):
        row = bytearray()
        sky = _mix(sky_top, sky_low, y / (HEIGHT * 0.7))
        for x in range(WIDTH):
            pixel = sky
            d = math.hypot(x - sun[0], y - sun[1])
            if d < sun[2] + 1:
                pixel = _mix(pixel, (244, 240, 230), 0.85 * min(1.0, sun[2] - d + 0.5))
            for (colour, *_), top in zip(ridges, tops):
                ridge = top[x]
                cover = max(0.0, min(1.0, y - ridge + 0.5))  # a smooth edge
                if cover > 0:
                    shade = _mix(colour, (30, 34, 40), (y - ridge) / HEIGHT * 0.6)
                    pixel = _mix(pixel, shade, cover)
            row.extend(pixel)
        rows.append(bytes(row))
    return _data_uri(_png(WIDTH, HEIGHT, rows))


@lru_cache(maxsize=1)
def light_busy() -> str:
    palette = [
        (255, 255, 255),
        (246, 239, 226),
        (226, 236, 246),
        (238, 246, 236),
        (250, 232, 236),
    ]
    rows = []
    for y in range(HEIGHT):
        row = bytearray()
        for x in range(WIDTH):
            # Overlapping stripes and dots in pale tones: light everywhere, and busy.
            a = int((x + y) / 29) % len(palette)
            b = int((x - y * 0.7) / 39) % len(palette)
            pixel = _mix(palette[a], palette[b], 0.5)
            if (x % 50 - 25) ** 2 + (y % 50 - 25) ** 2 < 100:
                pixel = _mix(pixel, (255, 255, 255), 0.9)
            row.extend(pixel)
        rows.append(bytes(row))
    return _data_uri(_png(WIDTH, HEIGHT, rows))
