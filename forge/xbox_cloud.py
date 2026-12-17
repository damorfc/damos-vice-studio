"""Xbox Series X|S Connected Storage client and local Xbox package importer/exporter.

Strictly scoped to Grand Theft Auto VI (Title ID 2035456122 / 0x7952987A).
Supports:
  - Live Xbox Connected Storage REST operations (with pluggable HTTP transport and XSTS token provider)
  - Connected Storage manifest atom validation and safe in-place atom replacement
  - Lock acquisition, persistence, and guaranteed release
  - Local Xbox Connected Storage ZIP and folder import/export (Save Game Data + Save Game Header)
"""

from __future__ import annotations

import copy
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
import uuid
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from .asav import AUTOSAVE_SLOT, AsavError, parse_asav_header
from .backups import atomic_write_bytes, sha256_hex, utc_now_iso


GTA6_TITLE_ID = "2035456122"  # 0x7952987A
GTA6_SCID = "00000000-0000-0000-0000-00007952987a"
GTA6_SCID_SUFFIX = "7952987a"
GTA6_PFN = "RockstarGamesInc.28872443D20A7_k2ss7vbb13xte"
GTA6_NAME = "Grand Theft Auto VI"

TITLE_STORAGE_BASE = "https://titlestorage.xboxlive.com"
BLOB_SAVE_DATA = "Save Game Data"
BLOB_SAVE_HEADER = "Save Game Header"
SLOT_NAME_RE = re.compile(r"^SARC[0-9]{4}$")
ATOM_UUID_RE = re.compile(r"^[0-9A-Fa-f-]{36}(?:,binary)?$")


class XboxCloudError(RuntimeError):
    """Structured error raised by Xbox Connected Storage operations."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code
        self.message = message


@dataclass
class XboxIdentity:
    xuid: str
    gamertag: str
    uhs: str
    xsts_token: str

    def validate(self) -> None:
        if not self.xuid or not self.xuid.isdigit():
            raise XboxCloudError("xbox_bad_identity", "XUID must be a numeric string")
        if not self.uhs or not self.xsts_token:
            raise XboxCloudError("xbox_bad_identity", "Missing UHS or XSTS token")

    def authorization_header(self) -> str:
        return f"XBL3.0 x={self.uhs};{self.xsts_token}"


@dataclass
class HttpResponse:
    status: int
    body: bytes
    headers: Dict[str, str]

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


def default_http_transport(
    method: str,
    url: str,
    headers: Dict[str, str],
    body: Optional[bytes] = None,
    timeout: float = 30.0,
) -> HttpResponse:
    """Standard library urllib HTTP transport for Xbox Live endpoints."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return HttpResponse(
                status=resp.status,
                body=resp.read(),
                headers={k.lower(): v for k, v in resp.headers.items()},
            )
    except urllib.error.HTTPError as exc:
        return HttpResponse(
            status=exc.code,
            body=exc.read() if exc.fp else b"",
            headers={k.lower(): v for k, v in exc.headers.items()} if exc.headers else {},
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise XboxCloudError("xbox_network_error", str(exc)) from exc


def require_gta6_target(target: Dict[str, str]) -> Dict[str, str]:
    """Strictly refuse any target that is not Grand Theft Auto VI."""
    title_id = str(target.get("title_id", ""))
    scid = str(target.get("scid", "")).lower()
    if title_id != GTA6_TITLE_ID or not scid.endswith(GTA6_SCID_SUFFIX):
        raise XboxCloudError(
            "xbox_wrong_title",
            f"Refusing non-GTA VI title target (title_id={title_id!r}, scid={scid!r})",
        )
    return target


def parse_manifest_atoms(manifest: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract and validate Connected Storage atoms from either dict or list manifest formats."""
    raw = manifest.get("atoms", manifest.get("Atoms"))
    atoms: List[Dict[str, Any]] = []

    if isinstance(raw, dict):
        atoms = [{"name": k, "atom": v} for k, v in raw.items()]
    elif isinstance(raw, list):
        for entry in raw:
            item = copy.deepcopy(entry)
            item["name"] = item.get("name", item.get("Name"))
            item["atom"] = item.get("atom", item.get("Atom"))
            if "Size" in item and "size" not in item:
                item["size"] = item["Size"]
            atoms.append(item)
    else:
        raise XboxCloudError("xbox_bad_manifest", "Manifest has no recognized atoms structure")

    seen = set()
    for atom in atoms:
        name = atom.get("name")
        ref = atom.get("atom")
        if not isinstance(name, str) or not name or name in seen:
            raise XboxCloudError("xbox_bad_manifest", f"Invalid or duplicate atom name: {name!r}")
        seen.add(name)
        if not isinstance(ref, str) or not ATOM_UUID_RE.fullmatch(ref):
            raise XboxCloudError("xbox_bad_manifest", f"Invalid atom reference: {ref!r}")
        try:
            uuid.UUID(ref.split(",", 1)[0])
        except ValueError as exc:
            raise XboxCloudError("xbox_bad_manifest", f"Malformed atom UUID: {ref!r}") from exc
        if "size" in atom and (not isinstance(atom["size"], int) or atom["size"] < 0):
            raise XboxCloudError("xbox_bad_manifest", f"Invalid atom size for {name!r}")
    return atoms


def update_manifest_atoms(manifest: Dict[str, Any], replacements: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Replace only targeted atom UUIDs/sizes while preserving all unknown manifest fields."""
    updated = copy.deepcopy(manifest)
    key = "atoms" if "atoms" in updated else "Atoms"
    raw = updated[key]

    if isinstance(raw, dict):
        for name, change in replacements.items():
            if name not in raw:
                raise XboxCloudError("xbox_bad_manifest", f"Cannot add unbacked atom {name!r}")
            raw[name] = change["atom"]
    elif isinstance(raw, list):
        matched = set()
        for entry in raw:
            name = entry.get("name", entry.get("Name"))
            if name in replacements:
                change = replacements[name]
                entry["atom" if "atom" in entry else "Atom"] = change["atom"]
                entry["size" if "Size" not in entry else "Size"] = change["size"]
                matched.add(name)
        if matched != set(replacements):
            missing = sorted(set(replacements) - matched)
            raise XboxCloudError("xbox_bad_manifest", f"Cannot add unbacked atoms: {missing}")
    else:
        raise XboxCloudError("xbox_bad_manifest", "Unsupported manifest atoms format")

    parse_manifest_atoms(updated)
    return updated


class XboxConnectedStorage:
    """Xbox Live Connected Storage client for GTA VI cloud saves."""

    def __init__(
        self,
        identity: XboxIdentity,
        target: Optional[Dict[str, str]] = None,
        *,
        transport: Callable[..., HttpResponse] = default_http_transport,
        base_url: str = TITLE_STORAGE_BASE,
        contract_version: str = "107",
        lock_file: Optional[Path] = None,
    ):
        self.identity = identity
        self.identity.validate()
        self.target = require_gta6_target(
            target
            or {
                "title_id": GTA6_TITLE_ID,
                "scid": GTA6_SCID,
                "pfn": GTA6_PFN,
                "xuid": identity.xuid,
            }
        )
        if self.target.get("xuid") and self.target["xuid"] != identity.xuid:
            raise XboxCloudError("xbox_account_mismatch", "Target XUID does not match signed-in identity")

        self.base_url = base_url.rstrip("/")
        if self.base_url != TITLE_STORAGE_BASE:
            raise XboxCloudError("xbox_bad_endpoint", "Cloud storage endpoint must be Microsoft titlestorage.xboxlive.com")

        self.transport = transport
        self.contract = contract_version
        self.lock_file = Path(lock_file) if lock_file else None
        self.root = f"{self.base_url}/connectedstorage/users/xuid({identity.xuid})/scids/{self.target['scid']}"

    def _headers(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        hdrs = {
            "Authorization": self.identity.authorization_header(),
            "x-xbl-contract-version": self.contract,
            "Accept": "application/json, */*",
            "Accept-Language": "en-US",
        }
        if self.target.get("pfn"):
            hdrs["x-xbl-pfn"] = self.target["pfn"]
        if extra:
            hdrs.update(extra)
        return hdrs

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: Optional[bytes] = None,
        extra_headers: Optional[Dict[str, str]] = None,
        expected: Tuple[int, ...] = (200,),
    ) -> HttpResponse:
        url = f"{self.root}/{path.lstrip('/')}"
        resp = self.transport(method, url, self._headers(extra_headers), body)
        if resp.status == 409:
            raise XboxCloudError("xbox_cloud_locked", "Connected Storage lock is currently held (HTTP 409)")
        if resp.status in (401, 403):
            raise XboxCloudError("xbox_auth_failed", f"Xbox Live rejected authorization (HTTP {resp.status})")
        if resp.status not in expected:
            snippet = resp.body[:200].decode("utf-8", "replace")
            raise XboxCloudError("xbox_http_error", f"HTTP {resp.status}: {snippet}")
        return resp

    def list_story_slots(self) -> List[Dict[str, Any]]:
        """List GTA VI story save containers (SARC0000..SARC0015) from Connected Storage."""
        resp = self._request("GET", "containers")
        data = resp.json()
        containers = data.get("containers", data.get("blobs", []))
        slots: List[Dict[str, Any]] = []
        for item in containers:
            name = str(item.get("name", item.get("fileName", ""))).split(",", 1)[0]
            if SLOT_NAME_RE.fullmatch(name):
                slots.append(
                    {
                        "slot": name,
                        "size": int(item.get("size", 0)),
                        "etag": item.get("etag", ""),
                        "updated_at": item.get("lastModified", ""),
                    }
                )
        # Collapse identical entries; conflicting versions must not be deletable.
        unique = {}
        for entry in slots:
            name = entry["slot"]
            if name not in unique:
                unique[name] = entry
            elif unique[name] != entry:
                unique[name]["etag"] = ""
        return sorted(unique.values(), key=lambda x: x["slot"])

    def acquire_lock(self, lock_id: Optional[str] = None) -> str:
        """Acquire a Connected Storage write lock and persist its ID on disk."""
        lid = lock_id or str(uuid.uuid4())
        self._request("POST", f"lock?lockId={quote(lid)}", expected=(200, 204))
        if self.lock_file:
            atomic_write_bytes(
                self.lock_file,
                json.dumps({"lock_id": lid, "xuid": self.identity.xuid, "acquired_at": utc_now_iso()}).encode("utf-8"),
            )
        return lid

    def release_lock(self, lock_id: str) -> None:
        """Release a Connected Storage write lock and remove local lock state."""
        try:
            self._request("DELETE", f"lock?lockId={quote(lock_id)}", expected=(200, 204, 404))
        finally:
            if self.lock_file:
                self.lock_file.unlink(missing_ok=True)

    def download_slot(self, slot: str) -> Dict[str, Any]:
        """Download a slot's manifest, Save Game Data blob, and Save Game Header blob."""
        if not SLOT_NAME_RE.fullmatch(slot):
            raise XboxCloudError("xbox_bad_slot", f"Not a GTA VI story slot: {slot!r}")

        manifest_resp = self._request("GET", f"blobs/{quote(slot)},manifest")
        manifest = manifest_resp.json()
        atoms = parse_manifest_atoms(manifest)
        by_name = {a["name"]: a for a in atoms}

        if BLOB_SAVE_DATA not in by_name:
            raise XboxCloudError("xbox_missing_blob", f"Slot {slot} manifest has no '{BLOB_SAVE_DATA}' atom")

        data_atom = by_name[BLOB_SAVE_DATA]["atom"]
        data_bytes = self._request("GET", f"atoms/{quote(data_atom, safe=',')}").body

        header_bytes = b""
        if BLOB_SAVE_HEADER in by_name:
            header_atom = by_name[BLOB_SAVE_HEADER]["atom"]
            header_bytes = self._request("GET", f"atoms/{quote(header_atom, safe=',')}").body

        return {
            "slot": slot,
            "manifest": manifest,
            "save_data": data_bytes,
            "save_header": header_bytes,
            "sha256": sha256_hex(data_bytes),
        }

    def delete_slot(self, slot: str, etag: str, backup_dir: Path) -> Dict[str, Any]:
        """Back up a live slot, then request conditional deletion under a write lock."""
        if not SLOT_NAME_RE.fullmatch(slot) or not etag or etag == "*" or any(c in etag for c in "\r\n"):
            raise XboxCloudError("xbox_bad_delete", "Refresh cloud slots before deleting; a valid slot and version are required")
        lock_id = self.acquire_lock()
        try:
            current = next((s for s in self.list_story_slots() if s["slot"] == slot), None)
            if not current or current["etag"] != etag:
                raise XboxCloudError("xbox_stale_slot", "Save changed or disappeared; refresh the cloud list")
            dl = self.download_slot(slot)
            if not dl["save_data"]:
                raise XboxCloudError("xbox_empty_save", "Cannot back up empty save; deletion cancelled")
            backup = Path(backup_dir) / f"{self.identity.xuid}-{slot}-{uuid.uuid4().hex}.zip"
            atomic_write_bytes(backup, export_xbox_zip(slot, dl["save_data"], dl["save_header"]))
            self._request("DELETE", f"blobs/{quote(slot)},manifest?lockId={quote(lock_id)}",
                          extra_headers={"If-Match": etag}, expected=(200, 204))
            if any(s["slot"] == slot for s in self.list_story_slots()):
                raise XboxCloudError("xbox_delete_unverified", f"Cloud still lists the slot; backup saved at {backup}")
            return {"slot": slot, "backup": str(backup)}
        finally:
            self.release_lock(lock_id)

    def upload_slot(
        self,
        slot: str,
        manifest: Dict[str, Any],
        save_data: bytes,
        save_header: bytes,
    ) -> Dict[str, Any]:
        """Safely upload updated Save Game Data + Save Game Header under a Connected Storage lock."""
        if not SLOT_NAME_RE.fullmatch(slot):
            raise XboxCloudError("xbox_bad_slot", f"Not a GTA VI story slot: {slot!r}")
        if not save_data:
            raise XboxCloudError("xbox_empty_save", "Refusing to upload empty Save Game Data")

        lock_id = self.acquire_lock()
        try:
            new_data_atom = f"{uuid.uuid4()},binary"
            new_header_atom = f"{uuid.uuid4()},binary"

            self._request(
                "PUT",
                f"atoms/{quote(new_data_atom, safe=',')}?lockId={quote(lock_id)}",
                body=save_data,
                extra_headers={"Content-Type": "application/octet-stream"},
                expected=(200, 201, 204),
            )
            replacements: Dict[str, Dict[str, Any]] = {
                BLOB_SAVE_DATA: {"atom": new_data_atom, "size": len(save_data)},
            }
            if save_header:
                self._request(
                    "PUT",
                    f"atoms/{quote(new_header_atom, safe=',')}?lockId={quote(lock_id)}",
                    body=save_header,
                    extra_headers={"Content-Type": "application/octet-stream"},
                    expected=(200, 201, 204),
                )
                replacements[BLOB_SAVE_HEADER] = {"atom": new_header_atom, "size": len(save_header)}

            new_manifest = update_manifest_atoms(manifest, replacements)
            self._request(
                "PUT",
                f"blobs/{quote(slot)},manifest?lockId={quote(lock_id)}",
                body=json.dumps(new_manifest).encode("utf-8"),
                extra_headers={"Content-Type": "application/json"},
                expected=(200, 201, 204),
            )
            return {
                "slot": slot,
                "data_atom": new_data_atom,
                "header_atom": new_header_atom if save_header else None,
                "size": len(save_data),
                "sha256": sha256_hex(save_data),
            }
        finally:
            self.release_lock(lock_id)


# ---------------------------------------------------------------------------
# Local Xbox Connected Storage ZIP / folder helpers
# ---------------------------------------------------------------------------

def export_xbox_zip(slot: str, save_data: bytes, save_header: bytes) -> bytes:
    """Bundle Save Game Data + Save Game Header into an Xbox Connected Storage ZIP archive."""
    if not SLOT_NAME_RE.fullmatch(slot):
        raise XboxCloudError("xbox_bad_slot", f"Invalid slot name: {slot!r}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{slot}/{BLOB_SAVE_DATA}", save_data)
        if save_header:
            zf.writestr(f"{slot}/{BLOB_SAVE_HEADER}", save_header)
    return buf.getvalue()


def import_xbox_zip(raw_zip: bytes) -> Dict[str, Dict[str, bytes]]:
    """Extract Xbox story save slots (Save Game Data / ASAV / JSAV) from a ZIP archive."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_zip))
    except zipfile.BadZipFile as exc:
        raise XboxCloudError("xbox_bad_zip", "File is not a valid ZIP archive") from exc

    found: Dict[str, Dict[str, bytes]] = {}
    with zf:
        expanded_total = 0
        for info in zf.infolist():
            if info.is_dir():
                continue
            if info.file_size < 0 or info.file_size > MAX_IMPORT_ENTRY_BYTES:
                raise XboxCloudError("xbox_zip_too_large", f"ZIP entry is too large: {info.filename}")
            expanded_total += info.file_size
            if expanded_total > MAX_IMPORT_TOTAL_BYTES:
                raise XboxCloudError("xbox_zip_too_large", "ZIP expands beyond the 256 MiB import limit")
            parts = [p for p in info.filename.replace("\\", "/").split("/") if p]
            if not parts or parts[0] == "__MACOSX" or parts[-1].startswith("._"):
                continue

            filename = parts[-1]
            data = zf.read(info)

            # Case 1: <SARC0000>/Save Game Data
            slot_match = next((p for p in parts if SLOT_NAME_RE.fullmatch(p)), None)
            if slot_match and filename == BLOB_SAVE_DATA:
                found.setdefault(slot_match, {})["save_data"] = data
            elif slot_match and filename == BLOB_SAVE_HEADER:
                found.setdefault(slot_match, {})["save_header"] = data
            # Case 2: Raw SARC0000 or ASAV/JSAV file directly inside the ZIP
            elif SLOT_NAME_RE.fullmatch(Path(filename).stem) or data[:4] in (b"ASAV", b"JSAV"):
                slot_key = Path(filename).stem if SLOT_NAME_RE.fullmatch(Path(filename).stem) else "SARC0000"
                found.setdefault(slot_key, {})["save_data"] = data

    # Filter out any entry without save_data
    found = {k: v for k, v in found.items() if "save_data" in v}
    if not found:
        raise XboxCloudError("xbox_no_saves_in_zip", "No GTA VI Xbox story saves found in ZIP")
    return found


RAR_MAGIC = b"Rar!\x1a\x07"  # RAR4 signature (kept for existing UI/import checks)
RAR5_MAGIC = b"Rar!\x1a\x07\x01\x00"
MAX_IMPORT_ENTRY_BYTES = 128 * 1024 * 1024
MAX_IMPORT_TOTAL_BYTES = 256 * 1024 * 1024


def import_xbox_rar(raw_rar: bytes) -> Dict[str, Dict[str, bytes]]:
    """Extract Xbox story save slots (Save Game Data / ASAV / JSAV) from a RAR archive."""
    if not (raw_rar.startswith(RAR_MAGIC) or raw_rar.startswith(RAR5_MAGIC)):
        raise XboxCloudError("xbox_bad_rar", "File is not a supported RAR4/RAR5 archive")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp).resolve()
        rar_file = tmp_root / "input.rar"
        out_dir = tmp_root / "out"
        out_dir.mkdir()
        rar_file.write_bytes(raw_rar)

        extracted_ok = False
        last_err = ""
        extractors: List[List[str]] = []
        if shutil.which("tar"):
            extractors.append(["tar", "-xf", str(rar_file), "-C", str(out_dir)])
        for exe, args in (
            (r"C:\Program Files\WinRAR\UnRAR.exe", ["x", "-o+", str(rar_file), str(out_dir) + os.sep]),
            (r"C:\Program Files\7-Zip\7z.exe", ["x", "-y", f"-o{out_dir}", str(rar_file)]),
        ):
            if Path(exe).is_file():
                extractors.append([exe, *args])

        for cmd in extractors:
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
                if proc.returncode == 0:
                    extracted_ok = True
                    break
                last_err = (proc.stderr or proc.stdout or "").strip()[:200]
            except OSError as exc:
                last_err = str(exc)

        if not extracted_ok:
            raise XboxCloudError("xbox_rar_extract_failed", f"Could not extract RAR archive: {last_err or 'no RAR extractor available'}")

        found: Dict[str, Dict[str, bytes]] = {}
        expanded_total = 0
        for fpath in out_dir.rglob("*"):
            if not fpath.is_file():
                continue
            resolved = fpath.resolve()
            if not resolved.is_relative_to(out_dir.resolve()):
                continue
            rel_parts = resolved.relative_to(out_dir.resolve()).parts
            if not rel_parts or rel_parts[0] == "__MACOSX" or rel_parts[-1].startswith("._"):
                continue

            filename = rel_parts[-1]
            entry_size = resolved.stat().st_size
            if entry_size > MAX_IMPORT_ENTRY_BYTES:
                raise XboxCloudError("xbox_rar_too_large", f"Extracted RAR entry is too large: {filename}")
            expanded_total += entry_size
            if expanded_total > MAX_IMPORT_TOTAL_BYTES:
                raise XboxCloudError("xbox_rar_too_large", "RAR expands beyond the 256 MiB import limit")
            data = resolved.read_bytes()
            slot_match = next((p for p in rel_parts if SLOT_NAME_RE.fullmatch(p)), None)
            if slot_match and filename == BLOB_SAVE_DATA:
                found.setdefault(slot_match, {})["save_data"] = data
            elif slot_match and filename == BLOB_SAVE_HEADER:
                found.setdefault(slot_match, {})["save_header"] = data
            elif SLOT_NAME_RE.fullmatch(Path(filename).stem) or data[:4] in (b"ASAV", b"JSAV"):
                slot_key = Path(filename).stem if SLOT_NAME_RE.fullmatch(Path(filename).stem) else "SARC0000"
                found.setdefault(slot_key, {})["save_data"] = data

    found = {k: v for k, v in found.items() if "save_data" in v}
    if not found:
        raise XboxCloudError("xbox_no_saves_in_rar", "No GTA VI Xbox story saves found in RAR")
    return found


# ---------------------------------------------------------------------------
# Automatic Local Xbox Save & Xbox App Environment Discovery
# ---------------------------------------------------------------------------

def _format_slot_label(slot: str, autosave_flag: int = 0) -> str:
    if slot == AUTOSAVE_SLOT or autosave_flag:
        return "Autosave"
    m = re.fullmatch(r"SARC([0-9]{4})", slot)
    if m:
        return f"Manual Save #{int(m.group(1)) + 1}"
    return "Story Save"


def _extract_asav_preview(raw_head: bytes, fallback_slot: str) -> Dict[str, Any]:
    """Read unencrypted mission title, completion %, and save type from an ASAV header."""
    try:
        hdr = parse_asav_header(raw_head)
        slot = hdr.slot or fallback_slot
        raw_title = (hdr.title or "").strip()
        is_auto = (slot == AUTOSAVE_SLOT) or bool(hdr.autosave_flag) or raw_title.lower().startswith("(autosave)")
        mission = re.sub(r"^\(autosave\)\s*", "", raw_title, flags=re.I).strip() or "Story Save"
        return {
            "slot": slot,
            "mission": mission,
            "percent": round(float(hdr.percent), 1),
            "saveType": "Autosave" if is_auto else _format_slot_label(slot, 0),
        }
    except AsavError:
        return {
            "slot": fallback_slot,
            "mission": "Story Save",
            "percent": None,
            "saveType": _format_slot_label(fallback_slot, 0),
        }


def _find_sibling_asav_preview(path: Path, slot: str) -> Optional[Dict[str, Any]]:
    """Look in nearby sibling folders (e.g. xbox-base/<slot>) for the matching ASAV header."""
    candidates = [
        path.parent / "xbox-base" / slot,
        path.parent.parent / "xbox-base" / slot,
        path.parent.parent.parent / "xbox-base" / slot,
    ]
    for cand in candidates:
        try:
            if cand.is_file():
                with cand.open("rb") as f:
                    head = f.read(0x180)
                if head[:4] == b"ASAV":
                    return _extract_asav_preview(head, slot)
        except OSError:
            continue
    return None


def _inspect_discovered_file(path: Path) -> Optional[Dict[str, Any]]:
    """Inspect a candidate file and return metadata including mission name & completion %."""
    try:
        size = path.stat().st_size
        if size < 16 or size > 64 * 1024 * 1024:
            return None
        with path.open("rb") as f:
            head = f.read(0x180)
    except OSError:
        return None

    fallback_slot = _guess_slot_from_path(path)
    if head[:4] == b"ASAV":
        preview = _extract_asav_preview(head, fallback_slot)
        return {"kind": "ASAV (Encrypted Xbox)", **preview}
    if head[:4] == b"JSAV":
        sib = _find_sibling_asav_preview(path, fallback_slot)
        if sib:
            tag = "Edited Copy" if "edited" in [p.lower() for p in path.parts] else "Decrypted Copy"
            return {"kind": f"JSAV ({tag})", **sib}
        return {
            "kind": "JSAV (Decrypted)",
            "slot": fallback_slot,
            "mission": "Story Save",
            "percent": None,
            "saveType": _format_slot_label(fallback_slot),
        }
    if head[:2] == b"PK" and any(tok in path.name.lower() for tok in ("sarc", "xbox", "gta", "save")):
        try:
            with zipfile.ZipFile(path, "r") as zf:
                for info in zf.infolist()[:64]:
                    name = info.filename.replace("\\", "/")
                    if BLOB_SAVE_DATA in name or SLOT_NAME_RE.search(name):
                        with zf.open(info) as zmember:
                            zhead = zmember.read(0x180)
                        if zhead[:4] == b"ASAV":
                            preview = _extract_asav_preview(zhead, fallback_slot)
                            return {"kind": "Xbox Save ZIP", **preview}
                        return {
                            "kind": "Xbox Save ZIP",
                            "slot": fallback_slot,
                            "mission": "Xbox Story Save",
                            "percent": None,
                            "saveType": _format_slot_label(fallback_slot),
                        }
        except (zipfile.BadZipFile, OSError):
            return None
    if head[:6] == RAR_MAGIC and any(tok in path.name.lower() for tok in ("sarc", "xbox", "gta", "save")):
        return {
            "kind": "Xbox Save RAR",
            "slot": fallback_slot,
            "mission": "Xbox Save Archive (RAR)",
            "percent": None,
            "saveType": _format_slot_label(fallback_slot),
        }
    return None


def _guess_slot_from_path(path: Path) -> str:
    for part in reversed(path.parts):
        m = re.search(r"SARC[0-9]{4}", part, re.I)
        if m:
            return m.group(0).upper()
    return "SARC0000"


def default_scan_locations() -> List[Tuple[str, Path, int]]:
    """Scan only the Xbox-managed local cloud cache, never personal export folders."""
    local_app = os.environ.get("LOCALAPPDATA")
    if not local_app:
        return []
    return [("Xbox Cloud Cache (WGS)", Path(local_app) / "Packages" / GTA6_PFN / "SystemAppData" / "wgs", 4)]


def discover_local_saves(
    locations: Optional[List[Tuple[str, Path, int]]] = None,
    *,
    max_results: int = 40,
) -> List[Dict[str, Any]]:
    """Scan common Xbox WGS and user folders for GTA VI ASAV, JSAV, or Xbox ZIP saves."""
    scan_list = locations if locations is not None else default_scan_locations()
    results: List[Dict[str, Any]] = []
    seen_paths = set()
    seen_content = set()

    for label, base_dir, max_depth in scan_list:
        if not base_dir.exists() or not base_dir.is_dir():
            continue
        base_depth = len(base_dir.parts)

        for root, dirs, files in os.walk(base_dir):
            root_path = Path(root)
            depth = len(root_path.parts) - base_depth
            if depth >= max_depth:
                dirs[:] = []

            for fname in files:
                fpath = root_path / fname
                low = fname.lower()
                # Fast pre-filter before opening files
                if not (
                    fname == BLOB_SAVE_DATA
                    or re.search(r"sarc[0-9]{4}", low)
                    or low.endswith((".sav", ".jsav", ".asav", ".zip", ".rar"))
                    or (label.startswith("Xbox Cloud Cache") and "." not in fname)
                ):
                    continue

                info = _inspect_discovered_file(fpath)
                if not info:
                    continue
                if label == "Xbox Cloud Cache (WGS)" and info["kind"] != "ASAV (Encrypted Xbox)":
                    continue
                resolved = str(fpath.resolve())
                if resolved in seen_paths:
                    continue
                seen_paths.add(resolved)
                try:
                    st = fpath.stat()
                    if label == "Xbox Cloud Cache (WGS)":
                        import hashlib
                        digest = hashlib.sha256(fpath.read_bytes()).digest()
                        if digest in seen_content:
                            continue
                        seen_content.add(digest)
                except OSError:
                    continue
                results.append(
                    {
                        "slot": info["slot"],
                        "mission": info["mission"],
                        "percent": info["percent"],
                        "saveType": info["saveType"],
                        "name": fname,
                        "path": resolved,
                        "location": label,
                        "kind": info["kind"],
                        "size": st.st_size,
                        "modifiedAt": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                )

    results.sort(key=lambda r: r["modifiedAt"], reverse=True)
    return results[:max_results]


def check_xbox_app_environment() -> Dict[str, Any]:
    """Detect whether the Windows Xbox app, Gaming Services, and GTA VI WGS folder exist locally."""
    local_app = os.environ.get("LOCALAPPDATA")
    wgs_dir = Path(local_app) / "Packages" / GTA6_PFN / "SystemAppData" / "wgs" if local_app else None
    xbox_pkg_dir = Path(local_app) / "Packages" if local_app else None

    xbox_app_installed = False
    if xbox_pkg_dir is not None and xbox_pkg_dir.exists():
        xbox_app_installed = any(p.name.startswith("Microsoft.GamingApp_") for p in xbox_pkg_dir.iterdir() if p.is_dir())

    gaming_services_running = False
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["sc", "query", "GamingServices"],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
            )
            gaming_services_running = "RUNNING" in (proc.stdout or "")
        except OSError:
            pass

    wgs_exists = wgs_dir is not None and wgs_dir.is_dir()
    wgs_files = discover_local_saves([("Xbox Cloud Cache (WGS)", wgs_dir, 4)], max_results=20) if wgs_exists else []

    return {
        "xboxAppInstalled": xbox_app_installed,
        "gamingServicesRunning": gaming_services_running,
        "wgsFolderFound": wgs_exists,
        "wgsPath": str(wgs_dir) if wgs_exists else None,
        "wgsSaveCount": len(wgs_files),
        "wgsSaves": wgs_files,
        "titleId": GTA6_TITLE_ID,
        "scid": GTA6_SCID,
    }


def launch_xbox_app() -> Dict[str, Any]:
    """Launch the Microsoft Xbox App directly on Windows."""
    if os.name != "nt":
        raise XboxCloudError("xbox_windows_only", "Opening the Xbox App is only supported on Windows")
    try:
        subprocess.Popen(
            ["explorer.exe", r"shell:AppsFolder\Microsoft.GamingApp_8wekyb3d8bbwe!Microsoft.Xbox.App"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        raise XboxCloudError("xbox_launch_failed", f"Could not launch Xbox App: {exc}") from exc
    return {"launched": True}
