"""100% offline pure-Python QR Code SVG generator (ISO/IEC 18004, Byte Mode, ECC Level M).

Zero third-party dependencies, zero network access. Supports Versions 1–10
(up to 213 UTF-8 bytes), which comfortably covers local LAN pairing URLs.
"""

from __future__ import annotations

import base64
from typing import Sequence

# GF(256) tables with primitive polynomial x^8 + x^4 + x^3 + x^2 + 1 (0x11D)
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]

# Version table for ECC Level M:
# version: (total_cw, ec_cw_per_block, g1_blocks, g1_data_cw, g2_blocks, g2_data_cw, align_centers)
_VERSION_TABLE_M: dict[int, tuple[int, int, int, int, int, int, tuple[int, ...]]] = {
    1: (26, 10, 1, 16, 0, 0, ()),
    2: (44, 16, 1, 28, 0, 0, (6, 18)),
    3: (70, 26, 1, 44, 0, 0, (6, 22)),
    4: (100, 18, 2, 32, 0, 0, (6, 26)),
    5: (134, 24, 2, 43, 0, 0, (6, 30)),
    6: (172, 16, 4, 27, 0, 0, (6, 34)),
    7: (196, 18, 4, 31, 0, 0, (6, 22, 38)),
    8: (242, 22, 2, 38, 2, 39, (6, 24, 42)),
    9: (292, 22, 3, 36, 2, 37, (6, 26, 46)),
    10: (346, 26, 4, 43, 1, 44, (6, 28, 50)),
}

# ECC Level M indicator bits = 00
_ECC_M_FORMAT_BITS = 0b00


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coeff in enumerate(poly):
            next_poly[j] ^= coeff
            next_poly[j + 1] ^= _gf_mul(coeff, factor)
        poly = next_poly
    return poly


def _rs_remainder(data: Sequence[int], ec_len: int) -> list[int]:
    gen = _rs_generator_poly(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = rem[i]
        if factor != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], factor)
    return rem[len(data) :]


def _select_version(byte_len: int) -> int:
    for version in range(1, 11):
        _total, _ec, g1_b, g1_d, g2_b, g2_d, _align = _VERSION_TABLE_M[version]
        total_data_cw = g1_b * g1_d + g2_b * g2_d
        # Overhead: 4-bit mode + (8 or 16)-bit length indicator
        header_bits = 4 + (8 if version <= 9 else 16)
        max_bytes = (total_data_cw * 8 - header_bits) // 8
        if byte_len <= max_bytes:
            return version
    raise ValueError(f"QR payload too long ({byte_len} bytes; max 213 bytes for Version 10-M)")


def _encode_data_codewords(payload: bytes, version: int) -> list[int]:
    _total, _ec, g1_b, g1_d, g2_b, g2_d, _align = _VERSION_TABLE_M[version]
    total_data_cw = g1_b * g1_d + g2_b * g2_d
    total_data_bits = total_data_cw * 8

    bits: list[int] = []

    def _append_bits(value: int, count: int) -> None:
        for shift in range(count - 1, -1, -1):
            bits.append((value >> shift) & 1)

    # Mode indicator: Byte (0100)
    _append_bits(0b0100, 4)
    # Character count indicator
    _append_bits(len(payload), 8 if version <= 9 else 16)
    # Payload bytes
    for b in payload:
        _append_bits(b, 8)

    # Terminator (up to 4 zero bits)
    term_len = min(4, total_data_bits - len(bits))
    bits.extend([0] * term_len)
    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords: list[int] = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i : i + 8]:
            val = (val << 1) | b
        codewords.append(val)

    # Pad codewords 0xEC, 0x11 alternating
    pad_bytes = (0xEC, 0x11)
    pad_idx = 0
    while len(codewords) < total_data_cw:
        codewords.append(pad_bytes[pad_idx & 1])
        pad_idx += 1
    return codewords


def _interleave_blocks(data_cw: list[int], version: int) -> list[int]:
    _total, ec_len, g1_b, g1_d, g2_b, g2_d, _align = _VERSION_TABLE_M[version]
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    offset = 0
    for _ in range(g1_b):
        blk = data_cw[offset : offset + g1_d]
        offset += g1_d
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_len))
    for _ in range(g2_b):
        blk = data_cw[offset : offset + g2_d]
        offset += g2_d
        data_blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_len))

    result: list[int] = []
    max_data_len = max(len(b) for b in data_blocks)
    for i in range(max_data_len):
        for blk in data_blocks:
            if i < len(blk):
                result.append(blk[i])
    for i in range(ec_len):
        for blk in ec_blocks:
            result.append(blk[i])
    return result


def _format_bits_for_mask(mask: int) -> int:
    data = (_ECC_M_FORMAT_BITS << 3) | (mask & 0b111)
    rem = data << 10
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= 0x537 << shift
    return ((data << 10) | rem) ^ 0x5412


def _version_bits(version: int) -> int:
    rem = version << 12
    for shift in range(5, -1, -1):
        if rem & (1 << (shift + 12)):
            rem ^= 0x1F25 << shift
    return (version << 12) | rem


def _build_base_matrix(version: int) -> tuple[list[list[bool]], list[list[bool]]]:
    size = 17 + 4 * version
    modules = [[False] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, dark: bool) -> None:
        if 0 <= r < size and 0 <= c < size:
            modules[r][c] = dark
            is_func[r][c] = True

    def _draw_finder(top: int, left: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = top + dr, left + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    dark = False
                elif dr in (0, 6) or dc in (0, 6):
                    dark = True
                elif 2 <= dr <= 4 and 2 <= dc <= 4:
                    dark = True
                else:
                    dark = False
                _set_func(r, c, dark)

    _draw_finder(0, 0)
    _draw_finder(0, size - 7)
    _draw_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        dark = (i % 2) == 0
        if not is_func[6][i]:
            _set_func(6, i, dark)
        if not is_func[i][6]:
            _set_func(i, 6, dark)

    # Alignment patterns
    centers = _VERSION_TABLE_M[version][6]
    for cy in centers:
        for cx in centers:
            if is_func[cy][cx]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) != 1
                    _set_func(cy + dr, cx + dc, dark)

    # Reserve format info areas
    for i in range(9):
        if i != 6:
            _set_func(8, i, False)
            _set_func(i, 8, False)
    for i in range(8):
        _set_func(8, size - 1 - i, False)
        _set_func(size - 1 - i, 8, False)
    # Always-dark module
    _set_func(size - 8, 8, True)

    # Version info areas (Versions >= 7)
    if version >= 7:
        vbits = _version_bits(version)
        for i in range(18):
            dark = bool((vbits >> i) & 1)
            a = size - 11 + (i % 3)
            b = i // 3
            _set_func(a, b, dark)
            _set_func(b, a, dark)

    return modules, is_func


def _place_codewords(
    modules: list[list[bool]],
    is_func: list[list[bool]],
    codewords: Sequence[int],
) -> None:
    size = len(modules)
    bit_idx = 0
    total_bits = len(codewords) * 8
    upward = True
    col = size - 1
    while col >= 1:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    if bit_idx < total_bits:
                        cw = codewords[bit_idx >> 3]
                        dark = bool((cw >> (7 - (bit_idx & 7))) & 1)
                    else:
                        dark = False
                    modules[r][c] = dark
                    bit_idx += 1
        upward = not upward
        col -= 2


def _mask_condition(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _write_format_bits(modules: list[list[bool]], mask: int) -> None:
    size = len(modules)
    fbits = _format_bits_for_mask(mask)
    # Around top-left finder
    for i in range(6):
        modules[i][8] = bool((fbits >> i) & 1)
    modules[7][8] = bool((fbits >> 6) & 1)
    modules[8][8] = bool((fbits >> 7) & 1)
    modules[8][7] = bool((fbits >> 8) & 1)
    for i in range(9, 15):
        modules[8][14 - i] = bool((fbits >> i) & 1)
    # Around top-right and bottom-left finders
    for i in range(8):
        modules[8][size - 1 - i] = bool((fbits >> i) & 1)
    for i in range(8, 15):
        modules[size - 15 + i][8] = bool((fbits >> i) & 1)
    modules[size - 8][8] = True


def _penalty_score(modules: list[list[bool]]) -> int:
    size = len(modules)
    score = 0

    # Rule 1: 5+ consecutive same-color modules in row or col
    for r in range(size):
        run_color = modules[r][0]
        run_len = 1
        for c in range(1, size):
            if modules[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    for c in range(size):
        run_color = modules[0][c]
        run_len = 1
        for r in range(1, size):
            if modules[r][c] == run_color:
                run_len += 1
            else:
                if run_len >= 5:
                    score += 3 + (run_len - 5)
                run_color = modules[r][c]
                run_len = 1
        if run_len >= 5:
            score += 3 + (run_len - 5)

    # Rule 2: 2x2 same-color blocks
    for r in range(size - 1):
        row0 = modules[r]
        row1 = modules[r + 1]
        for c in range(size - 1):
            v = row0[c]
            if v == row0[c + 1] == row1[c] == row1[c + 1]:
                score += 3

    # Rule 3: Finder-like patterns in rows/cols
    pat1 = (True, False, True, True, True, False, True, False, False, False, False)
    pat2 = (False, False, False, False, True, False, True, True, True, False, True)
    for r in range(size):
        row = modules[r]
        for c in range(size - 10):
            seg = tuple(row[c : c + 11])
            if seg == pat1 or seg == pat2:
                score += 40
    for c in range(size):
        for r in range(size - 10):
            seg = tuple(modules[r + k][c] for k in range(11))
            if seg == pat1 or seg == pat2:
                score += 40

    # Rule 4: Dark module balance
    dark_count = sum(1 for row in modules for cell in row if cell)
    total = size * size
    deviation = abs(dark_count * 20 - total * 10) // total
    score += deviation * 10
    return score


def generate_qr_matrix(text: str) -> list[list[bool]]:
    """Encodes UTF-8 `text` into a QR Code boolean matrix (True = dark module)."""
    payload = text.encode("utf-8")
    version = _select_version(len(payload))
    data_cw = _encode_data_codewords(payload, version)
    final_cw = _interleave_blocks(data_cw, version)

    base_modules, is_func = _build_base_matrix(version)
    _place_codewords(base_modules, is_func, final_cw)

    size = len(base_modules)
    best_matrix: list[list[bool]] | None = None
    best_penalty = 10**9
    for mask in range(8):
        cand = [row[:] for row in base_modules]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and _mask_condition(mask, r, c):
                    cand[r][c] = not cand[r][c]
        _write_format_bits(cand, mask)
        pen = _penalty_score(cand)
        if pen < best_penalty:
            best_penalty = pen
            best_matrix = cand

    assert best_matrix is not None
    return best_matrix


def render_qr_svg(
    text: str,
    border: int = 4,
    dark_color: str = "#0f172a",
    light_color: str = "#ffffff",
) -> str:
    """Renders `text` as a crisp, 100% offline SVG string."""
    matrix = generate_qr_matrix(text)
    size = len(matrix)
    quiet = max(2, int(border))
    total = size + 2 * quiet
    path_parts: list[str] = []
    for r, row in enumerate(matrix):
        y = r + quiet
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                width = c - start
                path_parts.append(f"M{start + quiet},{y}h{width}v1h-{width}z")
            else:
                c += 1
    path_d = "".join(path_parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'shape-rendering="crispEdges" role="img" aria-label="QR Code">'
        f'<rect width="100%" height="100%" fill="{light_color}"/>'
        f'<path d="{path_d}" fill="{dark_color}"/>'
        f"</svg>"
    )


def render_qr_data_uri(text: str, border: int = 4) -> str:
    """Returns a CSP-safe `data:image/svg+xml;base64,...` URI for `<img src=...>`."""
    svg_bytes = render_qr_svg(text, border=border).encode("utf-8")
    b64 = base64.b64encode(svg_bytes).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"
