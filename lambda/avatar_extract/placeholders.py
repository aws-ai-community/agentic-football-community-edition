"""Generic avatar images used when the real ones cannot be extracted.
These are drawn here with plain geometry and written with the standard
library only (no Pillow), so they work even when the extraction layer does
not load. They have the same names, sizes and formats as the real images:
a tintable grayscale diffuse and an RGB region mask per character (Red =
skin, Green = primary kit, Blue = secondary kit, black = hair/detail), and
one neutral 512x512 coach portrait.
"""
from __future__ import annotations
import struct
import zlib
from typing import Callable, Dict, List, Optional, Tuple

CHARACTERS = [
    "F_AfricaHair", "F_BrownHair", "F_RedHair",
    "M_AsiaHair", "M_BaldHair", "M_BlondHair",
]
COACHES = ["Female_Brown", "Female_White", "Female_Yellow", "Male_White", "Male_Yellow"]
SPRITE_SIZE = 64
COACH_SIZE = 512

RGB = Tuple[int, int, int]


def encode_png(width: int, height: int, rows: List[bytes], color_type: int) -> bytes:
    """Encode 8-bit rows as a PNG; color_type 2 = RGB, 6 = RGBA."""
    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body))
    raw = b"".join(b"\x00" + r for r in rows)
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


def _circle(cx: int, cy: int, r: int) -> Callable[[int, int], bool]:
    return lambda x, y: (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def _rect(x0: int, y0: int, x1: int, y1: int) -> Callable[[int, int], bool]:
    return lambda x, y: x0 <= x <= x1 and y0 <= y <= y1


# (region name, predicate) in paint order; later entries win.
_SPRITE_REGIONS: List[Tuple[str, Callable[[int, int], bool]]] = [
    ("skin", _circle(32, 16, 9)),
    ("skin", _rect(16, 27, 21, 44)),
    ("skin", _rect(42, 27, 47, 44)),
    ("skin", _rect(22, 54, 30, 61)),
    ("skin", _rect(33, 54, 41, 61)),
    ("primary", _rect(22, 26, 41, 45)),
    ("secondary", _rect(22, 46, 41, 53)),
    ("hair", lambda x, y: (x - 32) ** 2 + (y - 16) ** 2 <= 81 and y < 13),
]
_MASK_COLOURS: Dict[str, RGB] = {
    "skin": (255, 0, 0), "primary": (0, 255, 0), "secondary": (0, 0, 255), "hair": (0, 0, 0),
}


def _sprite_regions() -> List[List[Optional[str]]]:
    grid: List[List[Optional[str]]] = [[None] * SPRITE_SIZE for _ in range(SPRITE_SIZE)]
    for name, inside in _SPRITE_REGIONS:
        for y in range(SPRITE_SIZE):
            for x in range(SPRITE_SIZE):
                if inside(x, y):
                    grid[y][x] = name
    return grid


def sprite_pair() -> Tuple[bytes, bytes]:
    """Return (diffuse RGBA PNG, mask RGB PNG) for a generic player silhouette."""
    grid = _sprite_regions()

    def edge(x: int, y: int) -> bool:
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if not (0 <= nx < SPRITE_SIZE and 0 <= ny < SPRITE_SIZE) or grid[ny][nx] is None:
                return True
        return False

    diffuse_rows, mask_rows = [], []
    for y in range(SPRITE_SIZE):
        d, m = bytearray(), bytearray()
        for x in range(SPRITE_SIZE):
            region = grid[y][x]
            if region is None:
                d += bytes((0, 0, 0, 0))
                m += bytes((0, 0, 0))
            else:
                v = 70 if edge(x, y) else (205 if x < SPRITE_SIZE // 2 else 235)
                d += bytes((v, v, v, 255))
                m += bytes(_MASK_COLOURS[region])
        diffuse_rows.append(bytes(d))
        mask_rows.append(bytes(m))
    return (encode_png(SPRITE_SIZE, SPRITE_SIZE, diffuse_rows, 6),
            encode_png(SPRITE_SIZE, SPRITE_SIZE, mask_rows, 2))


def coach_portrait() -> bytes:
    """A neutral head-and-shoulders portrait on a dark disc, 512x512 RGBA."""
    c = COACH_SIZE // 2
    rows = []
    for y in range(COACH_SIZE):
        row = bytearray()
        for x in range(COACH_SIZE):
            head = (x - c) ** 2 + (y - 190) ** 2 <= 90 * 90
            body = ((x - c) / 170.0) ** 2 + ((y - 470) / 150.0) ** 2 <= 1.0
            disc = (x - c) ** 2 + (y - c) ** 2 <= 240 * 240
            if disc and (head or body):
                row += bytes((165, 170, 180, 255))
            elif disc:
                row += bytes((55, 60, 72, 255))
            else:
                row += bytes((0, 0, 0, 0))
        rows.append(bytes(row))
    return encode_png(COACH_SIZE, COACH_SIZE, rows, 6)


def all_placeholders() -> Dict[str, bytes]:
    """Every avatar file name (without extension handling) -> PNG bytes."""
    diffuse, mask = sprite_pair()
    coach = coach_portrait()
    out: Dict[str, bytes] = {}
    for ch in CHARACTERS:
        out[f"{ch}.diffuse.png"] = diffuse
        out[f"{ch}.mask.png"] = mask
    for co in COACHES:
        out[f"{co}.png"] = coach
    return out
