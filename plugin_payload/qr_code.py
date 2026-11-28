"""Minimal QR Code encoder for Signal linking URIs (stdlib only).

Byte mode, error-correction level L, versions 1-10 and mask 0 are enough for
`sgnl://linkdevice?...` URIs. No third-party runtime dependency is required.
"""

from __future__ import annotations

# (error-correction codewords per block, block count) for EC level L.
_L_BLOCKS = {
    1: (7, 1),
    2: (10, 1),
    3: (15, 1),
    4: (20, 1),
    5: (26, 1),
    6: (18, 2),
    7: (20, 2),
    8: (24, 2),
    9: (30, 2),
    10: (18, 4),
}
_ALIGNMENT = {
    1: (),
    2: (6, 18),
    3: (6, 22),
    4: (6, 26),
    5: (6, 30),
    6: (6, 34),
    7: (6, 22, 38),
    8: (6, 24, 42),
    9: (6, 26, 46),
    10: (6, 28, 50),
}
_TOTAL_CODEWORDS = {
    1: 26,
    2: 44,
    3: 70,
    4: 100,
    5: 134,
    6: 172,
    7: 196,
    8: 242,
    9: 292,
    10: 346,
}
_POLY = 0x11D


def _gf_mul(a: int, b: int) -> int:
    a &= 0xFF
    b &= 0xFF
    result = 0
    for _ in range(8):
        if b & 1:
            result ^= a
        high = a & 0x80
        a <<= 1
        if high:
            a ^= _POLY
        a &= 0xFF
        b >>= 1
    return result


def _gf_pow(base: int, exponent: int) -> int:
    result = 1
    for _ in range(exponent):
        result = _gf_mul(result, base)
    return result


def _rs_generator(length: int) -> list[int]:
    polynomial = [1]
    for index in range(length):
        factor = [1, _gf_pow(2, index)]
        product = [0] * (len(polynomial) + len(factor) - 1)
        for i, a in enumerate(polynomial):
            for j, b in enumerate(factor):
                product[i + j] ^= _gf_mul(a, b)
        polynomial = product
    return polynomial


def _rs_remainder(data: list[int], length: int) -> list[int]:
    generator = _rs_generator(length)
    remainder = [0] * length
    for byte in data:
        factor = byte ^ remainder.pop(0)
        remainder.append(0)
        for index, coefficient in enumerate(generator[1:]):
            remainder[index] ^= _gf_mul(coefficient, factor)
    return remainder


def _format_bits(ec_bits: int, mask: int) -> int:
    value = (ec_bits << 3) | mask
    remainder = value << 10
    while remainder.bit_length() > 10:
        remainder ^= 0x537 << (remainder.bit_length() - 11)
    return ((value << 10) | remainder) ^ 0x5412


def _version_bits(version: int) -> int:
    remainder = version << 12
    while remainder.bit_length() > 12:
        remainder ^= 0x1F25 << (remainder.bit_length() - 13)
    return (version << 12) | remainder


def _data_codewords(version: int) -> int:
    ec_per_block, blocks = _L_BLOCKS[version]
    return _TOTAL_CODEWORDS[version] - ec_per_block * blocks


def _make_codewords(payload: bytes, version: int) -> list[int]:
    ec_per_block, blocks = _L_BLOCKS[version]
    data_total = _data_codewords(version)
    count_bits = 8 if version <= 9 else 16
    bits = "0100"
    bits += format(len(payload), f"0{count_bits}b")
    bits += "".join(format(byte, "08b") for byte in payload)
    bits += "0000"
    bits += "0" * (-len(bits) % 8)
    codewords = [int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)]
    for index in range(len(codewords), data_total):
        codewords.append(0xEC if index % 2 == 0 else 0x11)

    short_length = data_total // blocks
    long_blocks = data_total % blocks
    data_blocks: list[list[int]] = []
    offset = 0
    for block in range(blocks):
        length = short_length + (1 if block < long_blocks else 0)
        data_blocks.append(codewords[offset : offset + length])
        offset += length
    ec_blocks = [_rs_remainder(block, ec_per_block) for block in data_blocks]

    result: list[int] = []
    for index in range(short_length + 1):
        for block in data_blocks:
            if index < len(block):
                result.append(block[index])
    for index in range(ec_per_block):
        for block in ec_blocks:
            result.append(block[index])
    return result


def _set_function(
    matrix: list[list[bool | None]],
    reserved: list[list[bool]],
    row: int,
    col: int,
    value: bool,
) -> None:
    if 0 <= row < len(matrix) and 0 <= col < len(matrix):
        matrix[row][col] = value
        reserved[row][col] = True


def _draw_finder(matrix, reserved, top: int, left: int) -> None:
    size = len(matrix)
    for dy in range(-1, 8):
        for dx in range(-1, 8):
            row, col = top + dy, left + dx
            if not (0 <= row < size and 0 <= col < size):
                continue
            inside = 0 <= dy <= 6 and 0 <= dx <= 6
            dark = inside and (
                dy in (0, 6) or dx in (0, 6) or (2 <= dy <= 4 and 2 <= dx <= 4)
            )
            _set_function(matrix, reserved, row, col, dark)


def encode(text: str, mask: int = 0) -> list[list[bool]]:
    """Return a square boolean matrix suitable for drawing on a Tk Canvas."""
    payload = text.encode("utf-8")
    version = next(
        (
            v
            for v in _L_BLOCKS
            if len(payload) <= (_data_codewords(v) - (2 if v <= 9 else 3))
        ),
        None,
    )
    if version is None:
        raise ValueError("内容过长，无法生成二维码。")

    size = 17 + version * 4
    matrix: list[list[bool | None]] = [[None] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    _draw_finder(matrix, reserved, 0, 0)
    _draw_finder(matrix, reserved, 0, size - 7)
    _draw_finder(matrix, reserved, size - 7, 0)

    for index in range(8, size - 8):
        value = index % 2 == 0
        _set_function(matrix, reserved, 6, index, value)
        _set_function(matrix, reserved, index, 6, value)

    centers = _ALIGNMENT[version]
    for row_center in centers:
        for col_center in centers:
            if (
                (row_center == 6 and col_center == 6)
                or (row_center == 6 and col_center == size - 7)
                or (row_center == size - 7 and col_center == 6)
            ):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) in (0, 2)
                    _set_function(
                        matrix, reserved, row_center + dr, col_center + dc, dark
                    )

    format_bits = _format_bits(0b01, mask)
    for index in range(15):
        bit = bool((format_bits >> index) & 1)
        if index < 6:
            _set_function(matrix, reserved, index, 8, bit)
        elif index == 6:
            _set_function(matrix, reserved, 7, 8, bit)
        elif index == 7:
            _set_function(matrix, reserved, 8, 8, bit)
        elif index == 8:
            _set_function(matrix, reserved, 8, 7, bit)
        else:
            _set_function(matrix, reserved, 8, 14 - index, bit)
        if index < 8:
            _set_function(matrix, reserved, 8, size - 1 - index, bit)
        else:
            _set_function(matrix, reserved, size - 15 + index, 8, bit)
    _set_function(matrix, reserved, size - 8, 8, True)

    if version >= 7:
        version_bits = _version_bits(version)
        for index in range(18):
            bit = bool((version_bits >> index) & 1)
            near = size - 11 + index % 3
            far = index // 3
            _set_function(matrix, reserved, far, near, bit)
            _set_function(matrix, reserved, near, far, bit)

    data_bits = "".join(
        format(byte, "08b") for byte in _make_codewords(payload, version)
    )
    bit_index = 0
    upward = True
    right = size - 1
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            row = size - 1 - vert if upward else vert
            for current_col in (right, right - 1):
                if not reserved[row][current_col]:
                    bit = bit_index < len(data_bits) and data_bits[bit_index] == "1"
                    matrix[row][current_col] = bit
                    bit_index += 1
        upward = not upward
        right -= 2

    for row in range(size):
        for col in range(size):
            if reserved[row][col]:
                continue
            value = bool(matrix[row][col])
            if mask == 0:
                invert = (row + col) % 2 == 0
            elif mask == 1:
                invert = row % 2 == 0
            elif mask == 2:
                invert = col % 3 == 0
            elif mask == 3:
                invert = (row + col) % 3 == 0
            elif mask == 4:
                invert = (row // 2 + col // 3) % 2 == 0
            elif mask == 5:
                invert = (row * col) % 2 + (row * col) % 3 == 0
            elif mask == 6:
                invert = ((row * col) % 2 + (row * col) % 3) % 2 == 0
            else:
                invert = ((row + col) % 2 + (row * col) % 3) % 2 == 0
            if invert:
                value = not value
            matrix[row][col] = value
    return [[bool(value) for value in row] for row in matrix]
