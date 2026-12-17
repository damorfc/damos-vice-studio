"""Xbox Series X|S GTA VI ASAV v2 container codec.

Implements:
  - ASAV header parsing & JOAAT signed-byte checksum (seed 0x4BF672ED)
  - Raw LZ4 block decompression & compression
  - PKCS#7 padding & AES-256-CTR encryption/decryption
  - Resumed SHA-256 HMAC integrity trailer (32 bytes)
  - Xbox Connected Storage "Save Game Header" blob (0x128 bytes, version 6)
  - User-supplied key file loader (JSON or text constants; never ships game keys)
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import struct
import time
from dataclasses import dataclass
from typing import Optional, Tuple

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


ASAV_MAGIC = b"ASAV"
HEADER_SIZE = 0x170
TRAILER_SIZE = 32
JOAAT_SEED = 0x4BF672ED
PLATFORM_PS5 = 1
PLATFORM_XBOX = 2
STORY_KIND = 1
STORY_MODE = 3
FLAG_ENCRYPTED = 0x80
FLAG_INTEGRITY = 0x100
STORY_FLAGS = FLAG_ENCRYPTED | FLAG_INTEGRITY
AUTOSAVE_SLOT = "SARC0015"
AUTOSAVE_FLAG = 0x10000
SGH_SIZE = 0x128
SGH_VERSION = 6
MAX_DECODED_SIZE = 64 * 1024 * 1024
MASK32 = 0xFFFFFFFF

# Expected SHA-256 fingerprint of the real GTA VI key tuple (reveals nothing about the keys)
GAME_KEYS_FINGERPRINT = "b988fa760a79070220eefecbf274a5fc549f49d4d983a1d54cb6ac878ec09ebb"
KEYS_SOURCE_URL = (
    "https://raw.githubusercontent.com/alfizari/GTA-6-Save-decrypt/"
    "ea3b8f4b83cd50c49c253016258994c5e912d7a9/gta6_save_tool.py"
)
KEYS_SOURCE_SHA256 = "c3d68ab1112b276d2bb91ceab80ad757e29e5216860b111b9e23ed3574605be4"

_SHA256_K = (
    0x428A2F98, 0x71374491, 0xB5C0FBCF, 0xE9B5DBA5, 0x3956C25B, 0x59F111F1, 0x923F82A4, 0xAB1C5ED5,
    0xD807AA98, 0x12835B01, 0x243185BE, 0x550C7DC3, 0x72BE5D74, 0x80DEB1FE, 0x9BDC06A7, 0xC19BF174,
    0xE49B69C1, 0xEFBE4786, 0x0FC19DC6, 0x240CA1CC, 0x2DE92C6F, 0x4A7484AA, 0x5CB0A9DC, 0x76F988DA,
    0x983E5152, 0xA831C66D, 0xB00327C8, 0xBF597FC7, 0xC6E00BF3, 0xD5A79147, 0x06CA6351, 0x14292967,
    0x27B70A85, 0x2E1B2138, 0x4D2C6DFC, 0x53380D13, 0x650A7354, 0x766A0ABB, 0x81C2C92E, 0x92722C85,
    0xA2BFE8A1, 0xA81A664B, 0xC24B8B70, 0xC76C51A3, 0xD192E819, 0xD6990624, 0xF40E3585, 0x106AA070,
    0x19A4C116, 0x1E376C08, 0x2748774C, 0x34B0BCB5, 0x391C0CB3, 0x4ED8AA4A, 0x5B9CCA4F, 0x682E6FF3,
    0x748F82EE, 0x78A5636F, 0x84C87814, 0x8CC70208, 0x90BEFFFA, 0xA4506CEB, 0xBEF9A3F7, 0xC67178F2,
)
_UNPACK_16U32 = struct.Struct(">16I").unpack_from


class AsavError(RuntimeError):
    """Structured error raised by ASAV container operations."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class KeyMaterial:
    key: bytes                  # 32-byte AES-256 key
    counter: bytes              # 16-byte initial CTR nonce/counter
    inner_state: Tuple[int, ...]  # 8 x u32 SHA-256 state after inner HMAC pad block
    outer_state: Tuple[int, ...]  # 8 x u32 SHA-256 state after outer HMAC pad block

    def fingerprint(self) -> str:
        payload = (
            b"save-garage xbox keys v1\0"
            + self.key
            + self.counter
            + struct.pack(">8I", *self.inner_state)
            + struct.pack(">8I", *self.outer_state)
        )
        return hashlib.sha256(payload).hexdigest()

    def to_json(self) -> str:
        return json.dumps(
            {
                "key": self.key.hex(),
                "counter": self.counter.hex(),
                "inner": [f"{w:08x}" for w in self.inner_state],
                "outer": [f"{w:08x}" for w in self.outer_state],
                "fingerprint": self.fingerprint(),
            },
            indent=2,
        )


@dataclass
class AsavHeader:
    version: int
    kind: int
    mode: int
    flags: int
    clear_end: int
    decoded_end: int
    timestamp: int
    title: str
    slot: str
    autosave_flag: int
    list_param: int
    percent: float
    slot_index: int
    checksum: int
    logical_end: int
    checksum_ok: bool


# ---------------------------------------------------------------------------
# Checksums & Keys
# ---------------------------------------------------------------------------

def joaat_signed(data: bytes, seed: int = JOAAT_SEED) -> int:
    """Jenkins one-at-a-time hash over signed bytes, seeded with 0x4BF672ED."""
    h = seed & MASK32
    for b in data:
        signed = b - 256 if b > 127 else b
        h = (h + signed) & MASK32
        h = (h + (h << 10)) & MASK32
        h ^= h >> 6
    h = (h + (h << 3)) & MASK32
    h ^= h >> 11
    return (h + (h << 15)) & MASK32


def compute_header_checksum(header_bytes: bytes) -> int:
    buf = bytearray(header_bytes[:HEADER_SIZE])
    buf[0x160:0x164] = b"\x00\x00\x00\x00"
    return joaat_signed(bytes(buf))


def parse_key_file(raw: bytes | str, *, verify_game_fingerprint: bool = True) -> KeyMaterial:
    """Load key material from JSON or gta6_save_tool.py text (never executes code)."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    doc = None
    try:
        doc = json.loads(text)
    except ValueError:
        pass

    try:
        if isinstance(doc, dict):
            km = KeyMaterial(
                key=bytes.fromhex(doc["key"]),
                counter=bytes.fromhex(doc["counter"]),
                inner_state=tuple(int(w, 16) for w in doc["inner"]),
                outer_state=tuple(int(w, 16) for w in doc["outer"]),
            )
        else:
            def _hex(name: str) -> bytes:
                m = re.search(rf'^{name}\s*=\s*bytes\.fromhex\(\s*"([0-9a-fA-F]+)"\s*\)', text, re.M)
                if not m:
                    raise ValueError(f"Missing {name}")
                return bytes.fromhex(m.group(1))

            def _words(name: str) -> Tuple[int, ...]:
                m = re.search(rf"^{name}\s*=\s*\(([^)]*)\)", text, re.M)
                if not m:
                    raise ValueError(f"Missing {name}")
                return tuple(int(w, 16) for w in re.findall(r"0[xX][0-9a-fA-F]{1,8}\b", m.group(1)))

            km = KeyMaterial(
                key=_hex("SAVE_KEY"),
                counter=_hex("INITIAL_COUNTER"),
                inner_state=_words("INNER_STATE"),
                outer_state=_words("OUTER_STATE"),
            )
    except (KeyError, ValueError, TypeError) as exc:
        raise AsavError("invalid_key_file", f"Could not parse key values: {exc}") from exc

    if len(km.key) != 32 or len(km.counter) != 16 or len(km.inner_state) != 8 or len(km.outer_state) != 8:
        raise AsavError("invalid_key_file", "Key material has incorrect lengths")
    if not all(0 <= w <= MASK32 for w in km.inner_state + km.outer_state):
        raise AsavError("invalid_key_file", "SHA-256 state word out of 32-bit range")
    if verify_game_fingerprint and km.fingerprint() != GAME_KEYS_FINGERPRINT:
        raise AsavError("key_fingerprint_mismatch", "Key file does not match GTA VI key fingerprint")
    return km


def fetch_official_key_file(
    *,
    url: str = KEYS_SOURCE_URL,
    expected_sha256: str = KEYS_SOURCE_SHA256,
    timeout: float = 20.0,
) -> bytes:
    """Download the pinned gta6_save_tool.py file and verify its SHA-256 before returning raw bytes."""
    import urllib.error
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "DamosGameSaveEditor/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(256 * 1024 + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise AsavError("key_download_failed", f"Could not download key file: {exc}") from exc

    if len(raw) > 256 * 1024:
        raise AsavError("key_download_failed", "Downloaded key file is unexpectedly large")
    actual_sha = hashlib.sha256(raw).hexdigest()
    if expected_sha256 and actual_sha != expected_sha256:
        raise AsavError("key_sha256_mismatch", "Downloaded file SHA-256 did not match expected checksum")
    return raw


# ---------------------------------------------------------------------------
# Crypto & Resumed SHA-256 Trailer
# ---------------------------------------------------------------------------

def aes_ctr_crypt(keys: KeyMaterial, data: bytes) -> bytes:
    cipher = Cipher(algorithms.AES(keys.key), modes.CTR(keys.counter))
    enc = cipher.encryptor()
    return enc.update(data) + enc.finalize()


def pkcs7_pad(data: bytes) -> bytes:
    pad_len = 16 - (len(data) % 16)
    return data + bytes([pad_len]) * pad_len


def pkcs7_unpad(data: bytes) -> bytes:
    if not data or len(data) % 16 != 0:
        raise AsavError("bad_padding", "Ciphertext length is not a multiple of 16")
    pad_len = data[-1]
    if not 1 <= pad_len <= 16 or data[-pad_len:] != bytes([pad_len]) * pad_len:
        raise AsavError("bad_padding", "Invalid PKCS#7 padding (wrong key or corrupt data)")
    return data[:-pad_len]


def _sha256_compress_blocks(state: Tuple[int, ...], blocks: bytes) -> Tuple[int, ...]:
    a0, b0, c0, d0, e0, f0, g0, h0 = state
    m = MASK32
    k_table = _SHA256_K

    for off in range(0, len(blocks), 64):
        w = list(_UNPACK_16U32(blocks, off))
        for i in range(16, 64):
            s0 = ((w[i - 15] >> 7) | (w[i - 15] << 25)) ^ ((w[i - 15] >> 18) | (w[i - 15] << 14)) ^ (w[i - 15] >> 3)
            s1 = ((w[i - 2] >> 17) | (w[i - 2] << 15)) ^ ((w[i - 2] >> 19) | (w[i - 2] << 13)) ^ (w[i - 2] >> 10)
            w.append((w[i - 16] + s0 + w[i - 7] + s1) & m)

        a, b, c, d, e, f, g, h = a0, b0, c0, d0, e0, f0, g0, h0
        for i in range(64):
            S1 = ((e >> 6) | (e << 26)) ^ ((e >> 11) | (e << 21)) ^ ((e >> 25) | (e << 7))
            ch = (e & f) ^ ((~e & m) & g)
            temp1 = (h + S1 + ch + k_table[i] + w[i]) & m
            S0 = ((a >> 2) | (a << 30)) ^ ((a >> 13) | (a << 19)) ^ ((a >> 22) | (a << 10))
            maj = (a & b) ^ (a & c) ^ (b & c)
            temp2 = (S0 + maj) & m

            h, g, f, e, d, c, b, a = g, f, e, (d + temp1) & m, c, b, a, (temp1 + temp2) & m

        a0 = (a0 + a) & m
        b0 = (b0 + b) & m
        c0 = (c0 + c) & m
        d0 = (d0 + d) & m
        e0 = (e0 + e) & m
        f0 = (f0 + f) & m
        g0 = (g0 + g) & m
        h0 = (h0 + h) & m

    return a0, b0, c0, d0, e0, f0, g0, h0


def sha256_resume(state: Tuple[int, ...], message: bytes) -> bytes:
    """Finish SHA-256 starting after one already-absorbed 64-byte block."""
    total_bytes = 64 + len(message)
    pad_zeros = (55 - total_bytes) % 64
    padded = message + b"\x80" + (b"\x00" * pad_zeros) + struct.pack(">Q", total_bytes * 8)
    return struct.pack(">8I", *_sha256_compress_blocks(state, padded))


def compute_integrity_trailer(keys: KeyMaterial, header_plus_ciphertext: bytes) -> bytes:
    inner = sha256_resume(keys.inner_state, header_plus_ciphertext)
    return sha256_resume(keys.outer_state, inner)


# ---------------------------------------------------------------------------
# Pure-Python Raw LZ4 Block Codec
# ---------------------------------------------------------------------------

def lz4_decompress_block(src: bytes, expected_size: int) -> bytes:
    """Decompress a raw LZ4 block into expected_size bytes."""
    if expected_size < 0 or expected_size > MAX_DECODED_SIZE:
        raise AsavError("lz4_bad_size", f"Invalid LZ4 output size: {expected_size}")

    out = bytearray()
    pos = 0
    end = len(src)

    while pos < end:
        token = src[pos]
        pos += 1

        lit_len = token >> 4
        if lit_len == 15:
            while pos < end:
                extra = src[pos]
                pos += 1
                lit_len += extra
                if extra != 255:
                    break
        if pos + lit_len > end:
            raise AsavError("lz4_corrupt", "Literal run exceeds input buffer")
        out.extend(src[pos : pos + lit_len])
        pos += lit_len

        if pos >= end:
            break

        if pos + 2 > end:
            raise AsavError("lz4_corrupt", "Truncated match offset")
        offset = src[pos] | (src[pos + 1] << 8)
        pos += 2
        if offset == 0 or offset > len(out):
            raise AsavError("lz4_corrupt", f"Invalid match offset {offset}")

        match_len = (token & 0x0F) + 4
        if (token & 0x0F) == 15:
            while pos < end:
                extra = src[pos]
                pos += 1
                match_len += extra
                if extra != 255:
                    break

        if len(out) + match_len > expected_size:
            raise AsavError("lz4_overflow", "Decompressed output exceeds declared size")

        # Handle overlapping copy (RLE-style matches where offset < match_len)
        match_start = len(out) - offset
        if offset >= match_len:
            out.extend(out[match_start : match_start + match_len])
        else:
            for i in range(match_len):
                out.append(out[match_start + i])

    if len(out) != expected_size:
        raise AsavError("lz4_size_mismatch", f"Expected {expected_size} bytes, got {len(out)}")
    return bytes(out)


def lz4_compress_block(data: bytes) -> bytes:
    """Compress bytes into a valid raw LZ4 block using a 4-byte hash table."""
    n = len(data)
    if n == 0:
        return b""

    out = bytearray()
    hash_table: dict[bytes, int] = {}
    anchor = 0
    pos = 0
    limit = n - 12  # LZ4 spec: last 5 bytes must be literals, last match >= 12 bytes before end

    def _write_length(buf: bytearray, extra: int) -> None:
        while extra >= 255:
            buf.append(255)
            extra -= 255
        buf.append(extra)

    while pos < limit:
        seq = data[pos : pos + 4]
        prev = hash_table.get(seq)
        hash_table[seq] = pos

        if prev is not None and 0 < (pos - prev) <= 0xFFFF and data[prev : prev + 4] == seq:
            # Extend match length
            match_len = 4
            max_match = (n - 5) - pos
            while match_len < max_match and data[prev + match_len] == data[pos + match_len]:
                match_len += 1

            lit_len = pos - anchor
            lit_tok = min(lit_len, 15)
            match_tok = min(match_len - 4, 15)
            out.append((lit_tok << 4) | match_tok)
            if lit_len >= 15:
                _write_length(out, lit_len - 15)
            out.extend(data[anchor:pos])

            offset = pos - prev
            out.append(offset & 0xFF)
            out.append((offset >> 8) & 0xFF)

            if match_len - 4 >= 15:
                _write_length(out, (match_len - 4) - 15)

            pos += match_len
            anchor = pos
        else:
            pos += 1

    # Final literal sequence
    last_lit = n - anchor
    lit_tok = min(last_lit, 15)
    out.append(lit_tok << 4)
    if last_lit >= 15:
        _write_length(out, last_lit - 15)
    out.extend(data[anchor:n])
    return bytes(out)


# ---------------------------------------------------------------------------
# ASAV Header, Decode, Encode & Xbox Save Game Header
# ---------------------------------------------------------------------------

def parse_asav_header(raw: bytes) -> AsavHeader:
    if len(raw) < HEADER_SIZE or raw[:4] != ASAV_MAGIC:
        raise AsavError("not_asav", "File does not start with an ASAV header")
    version, kind, mode, flags, hdr_size, clear_end, decoded_end = struct.unpack_from("<7I", raw, 4)
    if hdr_size != HEADER_SIZE:
        raise AsavError("bad_header", f"Unexpected header size 0x{hdr_size:x}")

    timestamp = struct.unpack_from("<Q", raw, 0x20)[0]
    title = raw[0x28:0x128].decode("utf-16-le", "replace").split("\x00", 1)[0]
    slot = raw[0x128:0x150].split(b"\x00", 1)[0].decode("ascii", "replace")
    autosave_flag, list_param = struct.unpack_from("<II", raw, 0x150)
    percent = struct.unpack_from("<f", raw, 0x158)[0]
    slot_index, checksum = struct.unpack_from("<II", raw, 0x15C)
    logical_end = struct.unpack_from("<I", raw, 0x168)[0]

    return AsavHeader(
        version=version,
        kind=kind,
        mode=mode,
        flags=flags,
        clear_end=clear_end,
        decoded_end=decoded_end,
        timestamp=timestamp,
        title=title,
        slot=slot,
        autosave_flag=autosave_flag,
        list_param=list_param,
        percent=percent,
        slot_index=slot_index,
        checksum=checksum,
        logical_end=logical_end,
        checksum_ok=(checksum == compute_header_checksum(raw)),
    )


def decode_asav(raw: bytes, keys: KeyMaterial) -> Tuple[AsavHeader, bytes]:
    """Verify checksum & trailer, decrypt AES-256-CTR payload, and LZ4-decompress JSAV."""
    hdr = parse_asav_header(raw)
    if hdr.version not in (PLATFORM_PS5, PLATFORM_XBOX):
        raise AsavError("unknown_version", f"Unsupported ASAV version {hdr.version}")
    if hdr.kind != STORY_KIND or hdr.mode != STORY_MODE or hdr.flags != STORY_FLAGS:
        raise AsavError("not_story_save", f"Not an encrypted GTA VI story save (kind={hdr.kind}, flags=0x{hdr.flags:x})")
    if not hdr.checksum_ok:
        raise AsavError("bad_header_checksum", "ASAV header checksum mismatch")
    if hdr.logical_end > len(raw) or hdr.logical_end < HEADER_SIZE + 16 + TRAILER_SIZE:
        raise AsavError("truncated_save", f"Container end 0x{hdr.logical_end:x} invalid for size 0x{len(raw):x}")

    covered = raw[: hdr.logical_end - TRAILER_SIZE]
    actual_tag = raw[hdr.logical_end - TRAILER_SIZE : hdr.logical_end]
    expected_tag = compute_integrity_trailer(keys, covered)
    if not hmac.compare_digest(actual_tag, expected_tag):
        raise AsavError("bad_integrity_tag", "ASAV integrity trailer mismatch (wrong keys or corrupted save)")

    ciphertext = covered[HEADER_SIZE:]
    padded_lz4 = aes_ctr_crypt(keys, ciphertext)
    lz4_block = pkcs7_unpad(padded_lz4)

    expected_lz4_len = hdr.clear_end - HEADER_SIZE
    if len(lz4_block) != expected_lz4_len:
        raise AsavError("lz4_length_mismatch", f"Header says {expected_lz4_len} compressed bytes, got {len(lz4_block)}")

    jsav = lz4_decompress_block(lz4_block, hdr.decoded_end - HEADER_SIZE)
    return hdr, jsav


def encode_asav(
    jsav: bytes,
    keys: KeyMaterial,
    *,
    slot: str = "SARC0000",
    title: str = "Manual Save",
    percent: float = 0.0,
    timestamp: Optional[int] = None,
    platform: int = PLATFORM_XBOX,
    template_header: Optional[bytes] = None,
) -> bytes:
    """Compress JSAV with LZ4, encrypt with AES-256-CTR, and wrap in an Xbox ASAV v2 container."""
    lz4_block = lz4_compress_block(jsav)
    ciphertext = aes_ctr_crypt(keys, pkcs7_pad(lz4_block))

    clear_end = HEADER_SIZE + len(lz4_block)
    decoded_end = HEADER_SIZE + len(jsav)
    logical_end = HEADER_SIZE + len(ciphertext) + TRAILER_SIZE
    ts = int(time.time()) if timestamp is None else int(timestamp)

    if template_header is not None and len(template_header) >= HEADER_SIZE:
        hdr = bytearray(template_header[:HEADER_SIZE])
        struct.pack_into("<I", hdr, 0x04, platform)
        struct.pack_into("<II", hdr, 0x18, clear_end, decoded_end)
        struct.pack_into("<Q", hdr, 0x20, ts)
        if title:
            hdr[0x28:0x128] = b"\x00" * 0x100
            title_bytes = title.encode("utf-16-le")[: 0x100 - 2]
            hdr[0x28 : 0x28 + len(title_bytes)] = title_bytes
        if percent is not None:
            struct.pack_into("<If", hdr, 0x154, int(round(float(percent) * 100)), float(percent))
        struct.pack_into("<I", hdr, 0x168, logical_end)
    else:
        hdr = bytearray(HEADER_SIZE)
        hdr[0:4] = ASAV_MAGIC
        struct.pack_into(
            "<7I",
            hdr,
            4,
            platform,
            STORY_KIND,
            STORY_MODE,
            STORY_FLAGS,
            HEADER_SIZE,
            clear_end,
            decoded_end,
        )
        struct.pack_into("<Q", hdr, 0x20, ts)
        title_bytes = title.encode("utf-16-le")[: 0x100 - 2]
        hdr[0x28 : 0x28 + len(title_bytes)] = title_bytes
        slot_bytes = slot.encode("ascii")[: 0x28 - 1]
        hdr[0x128 : 0x128 + len(slot_bytes)] = slot_bytes
        slot_idx = int(slot[4:]) if re.fullmatch(r"SARC[0-9]{4}", slot) else 0
        autosave_flag = AUTOSAVE_FLAG if slot == AUTOSAVE_SLOT else 0
        struct.pack_into("<IIfI", hdr, 0x150, autosave_flag, int(percent * 100), float(percent), slot_idx)
        struct.pack_into("<I", hdr, 0x168, logical_end)

    checksum = compute_header_checksum(bytes(hdr))
    struct.pack_into("<I", hdr, 0x160, checksum)

    covered = bytes(hdr) + ciphertext
    tag = compute_integrity_trailer(keys, covered)
    return covered + tag


def build_save_game_header(asav_bytes: bytes) -> bytes:
    """Build the 296-byte (0x128) Xbox Connected Storage 'Save Game Header' blob from an ASAV container."""
    hdr = parse_asav_header(asav_bytes)
    out = bytearray(SGH_SIZE)
    struct.pack_into("<I", out, 0x00, SGH_VERSION)
    struct.pack_into("<Q", out, 0x08, hdr.timestamp)
    title_bytes = hdr.title.encode("utf-16-le")[: 0x100 - 2]
    out[0x10 : 0x10 + len(title_bytes)] = title_bytes
    struct.pack_into("<I", out, 0x110, hdr.autosave_flag)
    struct.pack_into("<f", out, 0x114, hdr.percent)
    struct.pack_into("<I", out, 0x118, hdr.slot_index)
    struct.pack_into("<I", out, 0x11C, hdr.logical_end)
    struct.pack_into("<I", out, 0x120, hdr.checksum)
    return bytes(out)
