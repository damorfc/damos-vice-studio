"""JSAV binary archive reader/writer and format-preserving in-place JSON patcher.

GTA VI stores story saves inside a JSAV binary archive:
  - 16-byte header: b"JSAV" + version (u32) + section_count (u32) + reserved (u32)
  - N * 20-byte section directory entries: <IIIII (section_hash, flags, reserved, offset, length)
  - UTF-8 JSON sections (often format-sensitive, so mutations edit scalar tokens in place)
  - 16-byte aligned trailing padding
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from typing import Any, List, Tuple


JSAV_MAGIC = b"JSAV"
JSAV_HEADER_SIZE = 16
DIR_ENTRY_SIZE = 20
_DIR_STRUCT = struct.Struct("<IIIII")


class JsavError(RuntimeError):
    """Raised when a JSAV archive or JSON path is malformed."""


@dataclass
class SectionEntry:
    section_hash: int
    flags: int
    reserved: int
    offset: int
    length: int


class JsavArchive:
    """In-memory representation of a JSAV binary archive preserving gaps and formatting."""

    def __init__(
        self,
        header_prefix: bytes,
        entries: List[SectionEntry],
        sections: List[bytes],
        gaps: List[bytes],
        tail: bytes,
        original_size: int,
    ):
        self.header_prefix = header_prefix
        self.entries = entries
        self.sections = sections
        self.gaps = gaps
        self.tail = tail
        self.original_size = original_size
        self._dirty: set[int] = set()

    @classmethod
    def parse(cls, raw: bytes) -> "JsavArchive":
        if len(raw) < JSAV_HEADER_SIZE or raw[:4] != JSAV_MAGIC:
            raise JsavError("Not a JSAV binary (missing JSAV magic)")

        version, code_count, script_count = struct.unpack_from("<III", raw, 4)
        count = code_count + script_count
        dir_end = JSAV_HEADER_SIZE + count * DIR_ENTRY_SIZE
        if count == 0 or dir_end > len(raw):
            raise JsavError(f"Invalid JSAV section count {count}")

        entries: List[SectionEntry] = []
        previous_end = dir_end
        for i in range(count):
            sec_hash, flags, sec_res, offset, length = _DIR_STRUCT.unpack_from(raw, JSAV_HEADER_SIZE + i * DIR_ENTRY_SIZE)
            if length <= 0 or offset < dir_end or offset + length > len(raw):
                raise JsavError(f"Section 0x{sec_hash:08x} out of bounds ({offset}+{length} > {len(raw)})")
            if offset < previous_end:
                raise JsavError(
                    f"Section 0x{sec_hash:08x} overlaps or is out of directory order "
                    f"(starts at {offset}, previous section ends at {previous_end})"
                )
            entries.append(SectionEntry(sec_hash, flags, sec_res, offset, length))
            previous_end = offset + length

        # Preserve original order by offset
        header_prefix = raw[: entries[0].offset]
        sections: List[bytes] = []
        gaps: List[bytes] = []
        for i, entry in enumerate(entries):
            sec_bytes = raw[entry.offset : entry.offset + entry.length]
            sections.append(sec_bytes)
            if i + 1 < count:
                next_off = entries[i + 1].offset
                gaps.append(raw[entry.offset + entry.length : next_off])

        last = entries[-1]
        tail = raw[last.offset + last.length :].rstrip(b"\x00")
        return cls(header_prefix, entries, sections, gaps, tail, len(raw))

    @classmethod
    def build_new(cls, section_map: List[Tuple[int, bytes]]) -> "JsavArchive":
        """Construct a brand-new JSAV binary from a list of (section_hash, json_bytes)."""
        count = len(section_map)
        dir_end = JSAV_HEADER_SIZE + count * DIR_ENTRY_SIZE
        header_prefix = bytearray(dir_end)
        header_prefix[0:4] = JSAV_MAGIC
        struct.pack_into("<III", header_prefix, 4, 1, count, 0)

        entries: List[SectionEntry] = []
        sections: List[bytes] = []
        gaps: List[bytes] = []
        cursor = dir_end
        for i, (sec_hash, payload) in enumerate(section_map):
            json.loads(payload)  # Validate JSON
            entries.append(SectionEntry(sec_hash, 0, 0, cursor, len(payload)))
            sections.append(payload)
            cursor += len(payload)
            if i + 1 < count:
                gaps.append(b"")

        return cls(bytes(header_prefix), entries, sections, gaps, b"", cursor)

    def find_index(self, section_hash: int) -> int:
        for i, entry in enumerate(self.entries):
            if entry.section_hash == section_hash:
                return i
        raise JsavError(f"Section 0x{section_hash:08x} not found in JSAV archive")

    def has_section(self, section_hash: int) -> bool:
        return any(e.section_hash == section_hash for e in self.entries)

    def get_section_bytes(self, section_hash: int) -> bytes:
        return self.sections[self.find_index(section_hash)]

    def get_section_json(self, section_hash: int) -> Any:
        return json.loads(self.get_section_bytes(section_hash))

    def set_section_bytes(self, section_hash: int, new_bytes: bytes) -> None:
        idx = self.find_index(section_hash)
        try:
            json.loads(new_bytes)
        except ValueError as exc:
            raise JsavError(f"Section 0x{section_hash:08x} is not valid JSON: {exc}") from exc
        self.sections[idx] = new_bytes
        self._dirty.add(idx)

    def to_bytes(self, preserve_min_size: bool = False) -> bytes:
        out = bytearray(self.header_prefix)
        for i, sec in enumerate(self.sections):
            if i in self._dirty:
                json.loads(sec)
            self.entries[i].offset = len(out)
            self.entries[i].length = len(sec)
            out.extend(sec)
            if i < len(self.gaps):
                out.extend(self.gaps[i])
        out.extend(self.tail)
        self._dirty.clear()

        for i, entry in enumerate(self.entries):
            _DIR_STRUCT.pack_into(
                out,
                JSAV_HEADER_SIZE + i * DIR_ENTRY_SIZE,
                entry.section_hash,
                entry.flags,
                entry.reserved,
                entry.offset,
                entry.length,
            )

        # GTA VI 16-byte alignment padding (2..17 NUL bytes to next 16-byte boundary)
        pad_len = 2 + (-(len(out) + 2)) % 16
        out.extend(b"\x00" * pad_len)
        if preserve_min_size and len(out) < self.original_size:
            out.extend(b"\x00" * (self.original_size - len(out)))
        return bytes(out)


# ---------------------------------------------------------------------------
# Format-Preserving In-Place JSON Token Patcher
# ---------------------------------------------------------------------------

def _skip_ws(buf: bytes, pos: int) -> int:
    n = len(buf)
    while pos < n and buf[pos] in b" \t\r\n":
        pos += 1
    return pos


def _scan_string(buf: bytes, pos: int) -> int:
    """Given pos at opening quote '"', return index immediately after closing quote (C-speed)."""
    if pos >= len(buf) or buf[pos] != 34:
        raise JsavError(f"Expected JSON string at offset {pos}")
    i = pos + 1
    while True:
        q = buf.find(b'"', i)
        if q == -1:
            raise JsavError("Unterminated JSON string")
        # Count preceding backslashes to check if quote is escaped
        bs = 0
        j = q - 1
        while j > pos and buf[j] == 92:
            bs += 1
            j -= 1
        if (bs & 1) == 0:
            return q + 1
        i = q + 1


def _scan_value(buf: bytes, pos: int) -> Tuple[int, int]:
    """Return (start, end) byte span of the JSON value starting at pos."""
    pos = _skip_ws(buf, pos)
    if pos >= len(buf):
        raise JsavError("Unexpected end of JSON")
    ch = buf[pos]
    if ch == 34:  # '"'
        return pos, _scan_string(buf, pos)
    if ch in (123, 91):  # '{' or '['
        open_b = b"{" if ch == 123 else b"["
        close_b = b"}" if ch == 123 else b"]"
        depth = 1
        i = pos + 1
        n = len(buf)
        find = buf.find
        while i < n:
            nq = find(b'"', i)
            no = find(open_b, i)
            nc = find(close_b, i)
            if nc == -1:
                raise JsavError("Unterminated JSON container")
            # Pick earliest of quote, open, close
            nxt = nc
            kind = 0
            if no != -1 and no < nxt:
                nxt = no
                kind = 1
            if nq != -1 and nq < nxt:
                i = _scan_string(buf, nq)
                continue
            if kind == 1:
                depth += 1
            else:
                depth -= 1
                if depth == 0:
                    return pos, nxt + 1
            i = nxt + 1
        raise JsavError("Unterminated JSON container")

    # Primitive (number, true, false, null)
    i = pos
    n = len(buf)
    while i < n and buf[i] not in b" \t\r\n,}]":
        i += 1
    return pos, i


def locate_json_span(buf: bytes, path: List[str | int]) -> Tuple[int, int]:
    """Locate the exact byte span (start, end) of a value inside a UTF-8 JSON document."""
    start, end = _scan_value(buf, 0)
    for step in path:
        if isinstance(step, str):
            if buf[start] != ord("{"):
                raise JsavError(f"Expected JSON object for key {step!r}")
            pos = _skip_ws(buf, start + 1)
            found = False
            while pos < end and buf[pos] != ord("}"):
                k_end = _scan_string(buf, pos)
                key_name = json.loads(buf[pos:k_end])
                pos = _skip_ws(buf, k_end)
                if pos >= end or buf[pos] != ord(":"):
                    raise JsavError("Expected ':' after JSON key")
                v_start, v_end = _scan_value(buf, pos + 1)
                if key_name == step:
                    start, end = v_start, v_end
                    found = True
                    break
                pos = _skip_ws(buf, v_end)
                if pos < end and buf[pos] == ord(","):
                    pos = _skip_ws(buf, pos + 1)
            if not found:
                raise JsavError(f"JSON key {step!r} not found")
        elif isinstance(step, int):
            if buf[start] != ord("["):
                raise JsavError(f"Expected JSON array for index {step}")
            pos = _skip_ws(buf, start + 1)
            idx = 0
            found = False
            while pos < end and buf[pos] != ord("]"):
                v_start, v_end = _scan_value(buf, pos)
                if idx == step:
                    start, end = v_start, v_end
                    found = True
                    break
                idx += 1
                pos = _skip_ws(buf, v_end)
                if pos < end and buf[pos] == ord(","):
                    pos = _skip_ws(buf, pos + 1)
            if not found:
                raise JsavError(f"JSON array index {step} out of bounds")
        else:
            raise JsavError(f"Unsupported path step: {step!r}")
    return start, end


def json_get_raw(buf: bytes, path: List[str | int]) -> bytes:
    start, end = locate_json_span(buf, path)
    return buf[start:end]


def json_set_raw(buf: bytes, path: List[str | int], replacement: bytes, *, validate: bool = True) -> bytes:
    start, end = locate_json_span(buf, path)
    updated = buf[:start] + replacement + buf[end:]
    if validate:
        json.loads(updated)  # Guarantee valid JSON
    return updated


def json_set_array_items(buf: bytes, array_path: List[str | int], updates: dict[int, bytes]) -> bytes:
    """Replace multiple elements in a primitive JSON array in a single fast pass."""
    if not updates:
        return buf
    start, end = locate_json_span(buf, array_path)
    if buf[start] != 91 or buf[end - 1] != 93:
        raise JsavError("Target path is not a JSON array")
    inner = buf[start + 1 : end - 1]
    parts = inner.split(b",")
    for idx, val_bytes in updates.items():
        if idx < 0 or idx >= len(parts):
            raise JsavError(f"Array index {idx} out of bounds")
        old_tok = parts[idx]
        # Preserve leading/trailing whitespace around the token
        l_ws = len(old_tok) - len(old_tok.lstrip(b" \t\r\n"))
        r_ws = len(old_tok) - len(old_tok.rstrip(b" \t\r\n"))
        lead = old_tok[:l_ws]
        trail = old_tok[len(old_tok) - r_ws :] if r_ws else b""
        parts[idx] = lead + val_bytes + trail
    return buf[: start + 1] + b",".join(parts) + buf[end - 1 :]


def format_float_token(value: float) -> bytes:
    """Format a float cleanly as GTA VI writes it (e.g., 250.0, 100.0)."""
    text = f"{float(value):.6f}".rstrip("0")
    if text.endswith("."):
        text += "0"
    return text.encode("ascii")
