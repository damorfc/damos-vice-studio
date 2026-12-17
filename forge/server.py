"""Local HTTP JSON API and static web UI server for Xbox VI Forge."""

from __future__ import annotations

import argparse
import base64
import json
import math
import mimetypes
import ipaddress
import os
import re
import subprocess
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from . import APP_NAME, DEFAULT_PORT, __version__
from .asav import (
    AsavError,
    KEYS_SOURCE_URL,
    KeyMaterial,
    PLATFORM_XBOX,
    build_save_game_header,
    decode_asav,
    encode_asav,
    fetch_official_key_file,
    parse_asav_header,
    parse_key_file,
)
from .backups import BackupError, BackupManager, atomic_write_bytes, sha256_hex, utc_now_iso
from .editors import (
    EditorError,
    apply_ammo,
    apply_cheats,
    apply_garage,
    apply_money,
    apply_premium,
    apply_skills,
    apply_stat_edits,
    apply_world,
    patch_raw_scalar,
    read_stats,
    summarize_save,
)
from .jsav import JsavArchive, JsavError
from .updater import LiveUpdater, UpdaterError
from .xbox_cloud import (
    RAR_MAGIC,
    XboxCloudError,
    XboxConnectedStorage,
    XboxIdentity,
    check_xbox_app_environment,
    discover_local_saves,
    export_xbox_zip,
    import_xbox_rar,
    import_xbox_zip,
    launch_xbox_app,
)


MAX_IMPORT_FILE_BYTES = 64 * 1024 * 1024


DEFAULT_PREMIUM_CODES = (
    "DAMO-757S-MWU5",
    "DAMO-UGSP-CXT5",
    "DAMO-8J7R-SEPR",
    "DAMO-AQHP-HHZQ",
    "DAMO-CDDX-VQEQ",
    "DAMO-UUA3-NNL5",
    "DAMO-QZHL-P9UZ",
    "DAMO-ZCVS-LYG7",
    "DAMO-CM5T-8U4R",
    "DAMO-JMBU-JPP7",
)
UNLIMITED_VIP_CODES: tuple[str, ...] = (
    "DAMO-VIP-LIFETIME-9X7K",
    "DAMO-VIP-LIFETIME-4M8R",
)
PREMIUM_DURATION_SECONDS = 24 * 3600


class PremiumCodeManager:
    """Manages 24-hour timed & unlimited lifetime premium access codes persisted on disk with per-session unlock."""

    def __init__(self, codes_path: Path):
        self.codes_path = Path(codes_path)
        self.session_code: Optional[str] = None
        self._ensure_file()

    def _ensure_file(self) -> None:
        if not self.codes_path.exists():
            data: Dict[str, Dict[str, Any]] = {
                code: {"activatedAt": None, "expiresAt": None} for code in DEFAULT_PREMIUM_CODES
            }
            for code in UNLIMITED_VIP_CODES:
                data[code] = {"activatedAt": None, "expiresAt": None, "unlimited": True}
            atomic_write_bytes(self.codes_path, json.dumps(data, indent=2).encode("utf-8"))
            return
        try:
            raw = json.loads(self.codes_path.read_text(encoding="utf-8-sig"))
            if isinstance(raw, dict):
                changed = False
                for code in UNLIMITED_VIP_CODES:
                    entry = raw.get(code)
                    if not isinstance(entry, dict) or not entry.get("unlimited"):
                        raw[code] = {"activatedAt": None, "expiresAt": None, "unlimited": True}
                        changed = True
                if changed:
                    atomic_write_bytes(self.codes_path, json.dumps(raw, indent=2).encode("utf-8"))
        except (ValueError, OSError):
            pass

    def _load(self) -> Dict[str, Dict[str, Any]]:
        self._ensure_file()
        try:
            raw = json.loads(self.codes_path.read_text(encoding="utf-8-sig"))
            if not isinstance(raw, dict):
                return {}
            clean: Dict[str, Dict[str, Any]] = {}
            for code, value in raw.items():
                if not isinstance(code, str) or not isinstance(value, dict):
                    continue
                entry = dict(value)
                entry["unlimited"] = entry.get("unlimited") is True
                for field in ("activatedAt", "expiresAt"):
                    stamp = entry.get(field)
                    if isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or not math.isfinite(stamp):
                        entry[field] = None
                clean[code] = entry
            return clean
        except (ValueError, OSError):
            return {}

    def _save(self, data: Dict[str, Dict[str, Any]]) -> None:
        atomic_write_bytes(self.codes_path, json.dumps(data, indent=2).encode("utf-8"))

    def status(self, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        now = time.time() if now_ts is None else float(now_ts)
        if not self.session_code:
            return {"unlocked": False, "unlimited": False, "code": None, "expiresAt": None, "remainingSeconds": 0}
        codes = self._load()
        entry = codes.get(self.session_code)
        if not entry:
            self.session_code = None
            return {"unlocked": False, "unlimited": False, "code": None, "expiresAt": None, "remainingSeconds": 0}
        if entry.get("unlimited") is True:
            return {
                "unlocked": True,
                "unlimited": True,
                "code": self.session_code,
                "activatedAt": entry.get("activatedAt"),
                "expiresAt": None,
                "remainingSeconds": None,
            }
        expires_at = entry.get("expiresAt")
        if expires_at is None:
            self.session_code = None
            return {"unlocked": False, "unlimited": False, "code": None, "expiresAt": None, "remainingSeconds": 0}
        remaining = int(expires_at - now)
        if remaining <= 0:
            self.session_code = None
            return {"unlocked": False, "unlimited": False, "code": None, "expiresAt": expires_at, "remainingSeconds": 0}
        return {
            "unlocked": True,
            "unlimited": False,
            "code": self.session_code,
            "activatedAt": entry["activatedAt"],
            "expiresAt": entry["expiresAt"],
            "remainingSeconds": remaining,
        }

    def unlock(self, raw_code: str, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        now = time.time() if now_ts is None else float(now_ts)
        code = str(raw_code or "").strip().upper()
        if not code:
            raise EditorError("Please enter a premium code")
        codes = self._load()
        if code not in codes:
            raise EditorError("Invalid premium code")
        entry = codes[code]
        if entry.get("unlimited") is True:
            if entry.get("activatedAt") is None:
                entry["activatedAt"] = int(now)
                self._save(codes)
            self.session_code = code
            return self.status(now_ts=now)
        if entry.get("activatedAt") is None and entry.get("expiresAt") is None:
            entry["activatedAt"] = int(now)
            entry["expiresAt"] = int(now) + PREMIUM_DURATION_SECONDS
            self._save(codes)
        elif entry.get("expiresAt") is None:
            self.session_code = None
            raise EditorError("This premium code record is damaged and cannot be unlocked")
        remaining = int(entry["expiresAt"] - now)
        if remaining <= 0:
            self.session_code = None
            raise EditorError("This premium code has expired (24-hour timer ended)")
        self.session_code = code
        return self.status(now_ts=now)

    def lock(self) -> Dict[str, Any]:
        self.session_code = None
        return self.status()


class ForgeState:
    """Thread-safe application state holding workspace backups, loaded keys, and cloud config."""

    def __init__(self, data_dir: Path, web_dir: Path):
        self.data_dir = Path(data_dir).resolve()
        self.web_dir = Path(web_dir).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.backups = BackupManager(self.data_dir)
        self.keys_path = self.data_dir / "keys.json"
        self.presets_path = self.data_dir / "damos_presets.json"
        self.premium_codes = PremiumCodeManager(self.data_dir / "premium_codes.json")
        self.updater = LiveUpdater(self.web_dir.parent)
        self.keys: Optional[KeyMaterial] = None
        self.lock = threading.RLock()
        self._load_saved_keys()

    def list_presets(self) -> list[Dict[str, Any]]:
        with self.lock:
            if not self.presets_path.exists():
                return []
            try:
                data = json.loads(self.presets_path.read_text(encoding="utf-8"))
                return [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []
            except (ValueError, OSError):
                return []

    def save_preset(self, name: str, description: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            clean_name = str(name or "").strip()[:48]
            clean_description = str(description or "").strip()[:140]
            if not clean_name:
                raise EditorError("Preset name cannot be empty")
            if not isinstance(payload, dict) or not payload:
                raise EditorError("Preset must include at least one edit")
            presets = self.list_presets()
            preset_id = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-") or "preset"
            entry = {
                "id": f"{preset_id}-{time.time_ns()}",
                "name": clean_name,
                "description": clean_description,
                "createdAt": utc_now_iso(),
                "payload": payload,
            }
            presets.insert(0, entry)
            atomic_write_bytes(self.presets_path, json.dumps(presets, indent=2).encode("utf-8"))
            return entry

    def delete_preset(self, preset_id: str) -> bool:
        with self.lock:
            presets = self.list_presets()
            filtered = [p for p in presets if p.get("id") != preset_id]
            if len(filtered) == len(presets):
                return False
            atomic_write_bytes(self.presets_path, json.dumps(filtered, indent=2).encode("utf-8"))
            return True

    def _load_saved_keys(self) -> None:
        if self.keys_path.exists():
            try:
                self.keys = parse_key_file(self.keys_path.read_bytes(), verify_game_fingerprint=False)
            except AsavError:
                self.keys = None

    def set_keys(self, raw: bytes | str, *, verify_game_fingerprint: bool = True) -> KeyMaterial:
        with self.lock:
            km = parse_key_file(raw, verify_game_fingerprint=verify_game_fingerprint)
            atomic_write_bytes(self.keys_path, km.to_json().encode("utf-8"))
            self.keys = km
            return km

    def import_raw_save(
        self,
        slot: str,
        raw_bytes: bytes,
        *,
        source: str = "local",
        title: str = "Day Release",
        percent: float = 0.0,
        source_path: Optional[str] = None,
        manifest: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Import either an encrypted ASAV container or a decrypted JSAV binary into the workspace."""
        with self.lock:
            if not raw_bytes:
                raise EditorError("Empty save file")
            if len(raw_bytes) > MAX_IMPORT_FILE_BYTES:
                raise EditorError("Save file exceeds the 64 MiB import limit")

            template_b64: Optional[str] = None
            fmt = "jsav"
            is_autosave = slot == "SARC0015"

            if raw_bytes[:4] == b"ASAV":
                if self.keys is None:
                    raise AsavError("keys_required", "Encrypted Xbox ASAV save requires a key file first")
                hdr, jsav_bytes = decode_asav(raw_bytes, self.keys)
                slot = hdr.slot or slot
                title = hdr.title or title
                percent = float(hdr.percent)
                is_autosave = (slot == "SARC0015") or bool(hdr.autosave_flag) or title.lower().startswith("(autosave)")
                template_b64 = base64.b64encode(raw_bytes[:0x170]).decode("ascii")
                fmt = "asav"
            elif raw_bytes[:4] == b"JSAV":
                jsav_bytes = raw_bytes
            else:
                raise EditorError("Unrecognized save file (expected Xbox ZIP, ASAV container, or JSAV binary)")

            # Validate JSAV structure before saving
            JsavArchive.parse(jsav_bytes)

            # Always snapshot immutable original before any edits
            backup_rec = self.backups.create_backup(
                slot,
                jsav_bytes,
                label=f"Original ({source})",
                is_original=True,
                source=source,
            )

            mission = re.sub(r"^\(autosave\)\s*", "", title or "", flags=re.I).strip() or "Story Save"
            m_num = re.fullmatch(r"SARC([0-9]{4})", slot)
            save_type = "Autosave" if is_autosave else (f"Manual Save #{int(m_num.group(1)) + 1}" if m_num else "Story Save")

            meta = {
                "slot": slot,
                "title": title,
                "mission": mission,
                "saveType": save_type,
                "format": fmt,
                "percent": round(percent, 1),
                "source": source,
                "updatedAt": utc_now_iso(),
                "sha256": sha256_hex(jsav_bytes),
                "size": len(jsav_bytes),
                "originalBackupId": backup_rec.backup_id,
                "sourcePath": source_path,
                "templateHeaderB64": template_b64,
                "cloudManifest": manifest,
            }
            self.backups.save_active_slot(slot, jsav_bytes, meta)
            return meta

    def load_archive(self, slot: str) -> tuple[JsavArchive, Dict[str, Any]]:
        with self.lock:
            jsav_bytes, meta = self.backups.load_active_slot(slot)
            return JsavArchive.parse(jsav_bytes), meta

    def apply_edits(self, slot: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        with self.lock:
            jsav_bytes, meta = self.backups.load_active_slot(slot)
            archive = JsavArchive.parse(jsav_bytes)
            changes = []

            if "money" in payload and payload["money"]:
                changes.extend(apply_money(archive, payload["money"]))
            if "ammo" in payload and payload["ammo"]:
                changes.extend(apply_ammo(archive, payload["ammo"]))
            if "world" in payload and payload["world"]:
                changes.extend(apply_world(archive, payload["world"]))
            if "skills" in payload and payload["skills"]:
                changes.extend(apply_skills(archive, payload["skills"]))
            if "garage" in payload and payload["garage"]:
                changes.extend(apply_garage(archive, payload["garage"]))
            if "cheats" in payload and payload["cheats"]:
                changes.extend(apply_cheats(archive, payload["cheats"]))
            if "premium" in payload and payload["premium"]:
                changes.extend(apply_premium(archive, payload["premium"]))
            if "stats" in payload and payload["stats"]:
                changes.extend(apply_stat_edits(archive, payload["stats"]))
            if "raw" in payload and payload["raw"]:
                for item in payload["raw"]:
                    changes.append(patch_raw_scalar(archive, item["section"], item["path"], item["value"]))

            if not changes:
                return {"changed": False, "changes": [], "summary": summarize_save(archive)}

            # Pre-edit safety snapshot
            self.backups.create_backup(slot, jsav_bytes, label="Before edit", is_original=False, source="edit")

            new_bytes = archive.to_bytes()
            # Re-parse to verify integrity after write
            verified = JsavArchive.parse(new_bytes)

            meta["updatedAt"] = utc_now_iso()
            meta["sha256"] = sha256_hex(new_bytes)
            meta["size"] = len(new_bytes)
            self.backups.save_active_slot(slot, new_bytes, meta)
            return {"changed": True, "changes": changes, "meta": meta, "summary": summarize_save(verified)}

    def save_ready_package_to_disk(self, slot: str) -> Dict[str, Any]:
        """Write ready-to-send edited save (re-encrypted Xbox ASAV + Save Game Header if keys loaded, else JSAV) to outbox."""
        with self.lock:
            jsav_bytes, meta = self.backups.load_active_slot(slot)
            keys = self.keys
        out_dir = self.data_dir / "ready_to_send" / slot
        out_dir.mkdir(parents=True, exist_ok=True)
        written: list[str] = []

        if keys is not None:
            tpl = base64.b64decode(meta["templateHeaderB64"]) if meta.get("templateHeaderB64") else None
            asav_bytes = encode_asav(
                jsav_bytes,
                keys,
                slot=slot,
                title=meta.get("title", "Story Save"),
                percent=float(meta.get("percent", 0.0)),
                platform=PLATFORM_XBOX,
                template_header=tpl,
            )
            sgh_bytes = build_save_game_header(asav_bytes)
            p_data = out_dir / "Save Game Data"
            p_hdr = out_dir / "Save Game Header"
            p_zip = out_dir / f"{slot}-xbox.zip"
            atomic_write_bytes(p_data, asav_bytes)
            atomic_write_bytes(p_hdr, sgh_bytes)
            atomic_write_bytes(p_zip, export_xbox_zip(slot, asav_bytes, sgh_bytes))
            written = [str(p_data), str(p_hdr), str(p_zip)]
            mode = "xbox_asav_encrypted"
        else:
            p_jsav = out_dir / f"{slot}.jsav"
            atomic_write_bytes(p_jsav, jsav_bytes)
            written = [str(p_jsav)]
            mode = "jsav_decrypted"

        return {"slot": slot, "folder": str(out_dir), "files": written, "mode": mode, "sha256": sha256_hex(jsav_bytes)}

    def export_slot(self, slot: str, *, as_xbox_zip: bool = True, use_original: bool = False) -> tuple[str, str, bytes]:
        with self.lock:
            jsav_bytes, meta = self.backups.load_active_slot(slot)
            if use_original:
                orig_id = meta.get("originalBackupId")
                if orig_id:
                    jsav_bytes = self.backups.read_backup(orig_id)
            keys = self.keys
        suffix = "-clean" if use_original else ""
        if as_xbox_zip and keys is not None:
            tpl = base64.b64decode(meta["templateHeaderB64"]) if meta.get("templateHeaderB64") else None
            asav_bytes = encode_asav(
                jsav_bytes,
                keys,
                slot=slot,
                title=meta.get("title", "Manual Save"),
                percent=float(meta.get("percent", 0.0)),
                platform=PLATFORM_XBOX,
                template_header=tpl,
            )
            sgh_bytes = build_save_game_header(asav_bytes)
            zip_bytes = export_xbox_zip(slot, asav_bytes, sgh_bytes)
            return f"{slot}{suffix}-xbox.zip", "application/zip", zip_bytes
        if as_xbox_zip:
            import io, zipfile
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr(f"{slot}/{slot}.jsav", jsav_bytes)
            return f"{slot}{suffix}-save.zip", "application/zip", buf.getvalue()
        return f"{slot}{suffix}.jsav", "application/octet-stream", jsav_bytes

    def extract_path_to_zip(self, raw_path: str, slot_hint: str = "SARC0000") -> tuple[str, bytes]:
        """Extract any discovered local save file straight into a clean .zip before importing or applying cheats."""
        import io, zipfile
        target = Path(str(raw_path or "")).resolve()
        if not target.is_file():
            raise EditorError("Save file no longer exists on disk")
        slot = slot_hint if re.fullmatch(r"SARC[0-9]{4}", str(slot_hint or "")) else "SARC0000"
        data = target.read_bytes()
        if data[:2] == b"PK":
            return f"{slot}-clean.zip", data
        if data[:4] == b"ASAV":
            sib_hdr = target.parent / "Save Game Header"
            sgh = sib_hdr.read_bytes() if sib_hdr.is_file() else build_save_game_header(data)
            return f"{slot}-clean-xbox.zip", export_xbox_zip(slot, data, sgh)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{slot}/{target.name}", data)
        return f"{slot}-clean.zip", buf.getvalue()


def build_demo_jsav() -> bytes:
    """Create a realistic synthetic GTA VI JSAV story save for local testing and exploration."""
    from .editors import (
        CHECKING_BOXES,
        CLOCK_KEYS,
        CODE_ROOT,
        ITEM_CHECKING,
        ITEM_CURRENCY_CASH,
        ITEM_SAVINGS,
        ITEM_WALLET,
        K_ARMOUR,
        K_ARMOUR_PARTS,
        K_GUID,
        K_HEALTH,
        K_INVS,
        K_ITEM,
        K_LEDGER_BALANCE,
        K_MAIN,
        K_MAX_ARMOUR,
        K_MAX_HEALTH,
        K_OUTFITS,
        K_PARENT,
        K_PARENTS,
        K_QTY,
        K_SLOT,
        K_STAT_BASES,
        K_STAT_INT64_GROUP,
        K_STAT_OWNERS,
        K_STAT_VALUES,
        LEDGER_CHECKING,
        LEDGER_SAVINGS,
        SAVINGS_BOXES,
        SCRIPT_ROOT,
        SEC_INV,
        SEC_LEDGER,
        SEC_LOOKS,
        SEC_PED,
        SEC_PERSIST,
        SEC_SIMPLE,
        SEC_SKILLS,
        SEC_GARAGE,
        SEC_CHEATS,
        SEC_SPAWN,
        SEC_STATS,
        SLOT_AMMO,
        SLOT_CASH_WALLET,
        SPAWN_DATA,
        SPAWN_LAST_TIME,
        SPAWN_SUB,
        STAT_CASH,
        STAT_CHECKING,
        STAT_COMBINED,
        STAT_SAVINGS,
        joaat,
    )

    def _make_inv(checking_vals, savings_vals, cash_val, ammo_pairs):
        guids = [1, 2, 3, 4]
        parent_guids = [0, 1, 2, 3, 4]
        parents = [0, 1, 1, 1]
        items = [joaat("character"), ITEM_CHECKING, ITEM_SAVINGS, ITEM_WALLET]
        slots = [0, joaat("slotid_banks"), joaat("slotid_banks"), joaat("slotid_wallet")]
        qtys = [1, 1, 1, 1]
        next_guid = 10

        # Checking boxes + currency rows
        for (box_item, box_slot, _), amt in zip(CHECKING_BOXES, checking_vals):
            box_guid = next_guid
            next_guid += 1
            parent_guids.append(box_guid)
            box_pg_idx = len(parent_guids) - 1
            guids.append(box_guid)
            parents.append(2)  # parent_guids[2] == 2 == ITEM_CHECKING
            items.append(box_item)
            slots.append(joaat("slotid_currency_cash_container"))
            qtys.append(1)

            cash_guid = next_guid
            next_guid += 1
            guids.append(cash_guid)
            parents.append(box_pg_idx)
            items.append(ITEM_CURRENCY_CASH)
            slots.append(box_slot)
            qtys.append(amt)

        # Savings boxes + currency rows
        for (box_item, box_slot, _), amt in zip(SAVINGS_BOXES[:3], savings_vals):
            box_guid = next_guid
            next_guid += 1
            parent_guids.append(box_guid)
            box_pg_idx = len(parent_guids) - 1
            guids.append(box_guid)
            parents.append(3)  # parent_guids[3] == 3 == ITEM_SAVINGS
            items.append(box_item)
            slots.append(joaat("slotid_currency_cash_container"))
            qtys.append(1)

            cash_guid = next_guid
            next_guid += 1
            guids.append(cash_guid)
            parents.append(box_pg_idx)
            items.append(ITEM_CURRENCY_CASH)
            slots.append(box_slot)
            qtys.append(amt)

        # Wallet cash row
        guids.append(next_guid)
        next_guid += 1
        parents.append(4)  # parent_guids[4] == 4 == ITEM_WALLET
        items.append(ITEM_CURRENCY_CASH)
        slots.append(SLOT_CASH_WALLET)
        qtys.append(cash_val)

        # Ammo rows
        for ammo_name, count in ammo_pairs:
            guids.append(next_guid)
            next_guid += 1
            parents.append(1)  # character root
            items.append(joaat(ammo_name))
            slots.append(SLOT_AMMO)
            qtys.append(count)

        return {
            K_PARENTS: parent_guids,
            K_MAIN: {
                K_GUID: guids,
                K_PARENT: parents,
                K_ITEM: items,
                K_SLOT: slots,
                K_QTY: qtys,
            },
        }

    lucia_inv = _make_inv(
        [15000, 10000, 0, 0],
        [5000, 20000, 0],
        1250,
        [("ammo_pistol", 48), ("ammo_smg", 90), ("ammo_assault_rifle", 120), ("ammo_shotgun", 24)],
    )
    jason_inv = _make_inv(
        [15000, 10000, 0, 0],
        [5000, 20000, 0],
        840,
        [("ammo_revolver", 36), ("ammo_assault_rifle", 60), ("ammo_sniper", 15), ("ammo_launched_rpg", 2)],
    )

    sec_inv = json.dumps({CODE_ROOT: {f"$0x{SEC_INV:08x}": {K_INVS: [lucia_inv, jason_inv]}}}).encode("utf-8")
    sec_stats = json.dumps(
        {
            CODE_ROOT: {
                f"$0x{SEC_STATS:08x}": {
                    K_STAT_INT64_GROUP: {
                        K_STAT_BASES: [STAT_CHECKING, STAT_CASH, STAT_COMBINED, STAT_SAVINGS, STAT_CHECKING, STAT_CASH, STAT_COMBINED, STAT_SAVINGS],
                        K_STAT_OWNERS: [1, 1, 1, 1, 2, 2, 2, 2],
                        K_STAT_VALUES: [25000, 1250, 26250, 25000, 25000, 840, 25840, 25000],
                    }
                }
            }
        }
    ).encode("utf-8")
    sec_ledger = json.dumps(
        {
            CODE_ROOT: {
                f"$0x{SEC_LEDGER:08x}": {
                    LEDGER_CHECKING: [{K_LEDGER_BALANCE: 25000}],
                    LEDGER_SAVINGS: [{K_LEDGER_BALANCE: 25000}],
                }
            }
        }
    ).encode("utf-8")
    clock_obj = {
        CLOCK_KEYS["year"]: 2026,
        CLOCK_KEYS["month"]: 10,  # 0-based (November)
        CLOCK_KEYS["day"]: 19,
        CLOCK_KEYS["hour"]: 14,
        CLOCK_KEYS["minute"]: 30,
        CLOCK_KEYS["second"]: 0,
    }
    sec_simple = json.dumps({CODE_ROOT: {f"$0x{SEC_SIMPLE:08x}": clock_obj}}).encode("utf-8")
    sec_persist = json.dumps({CODE_ROOT: {f"$0x{SEC_PERSIST:08x}": clock_obj}}).encode("utf-8")
    sec_spawn = json.dumps(
        {
            SCRIPT_ROOT: {
                f"$0x{SEC_SPAWN:08x}": {
                    SPAWN_SUB: {
                        SPAWN_DATA: {
                            "$0x2118c848": {"$x": -1027.002930, "$y": -203.988480, "$z": 2.974643},
                            SPAWN_LAST_TIME: 1795098600,
                        }
                    }
                }
            }
        }
    ).encode("utf-8")
    sec_ped = json.dumps(
        {
            CODE_ROOT: {
                f"$0x{SEC_PED:08x}": {
                    "$0x0c928991": {"$x": -1027.199219, "$y": -204.461548, "$z": 2.743736},
                    K_HEALTH: 85.0,
                    K_MAX_HEALTH: 100.0,
                }
            }
        }
    ).encode("utf-8")
    sec_looks = json.dumps(
        {
            CODE_ROOT: {
                f"$0x{SEC_LOOKS:08x}": {
                    K_OUTFITS: {
                        "lucia": {K_ARMOUR_PARTS: {"vest": {K_ARMOUR: 25.0, K_MAX_ARMOUR: 100.0}}},
                        "jason": {K_ARMOUR_PARTS: {"vest": {K_ARMOUR: 40.0, K_MAX_ARMOUR: 100.0}}},
                    }
                }
            }
        }
    ).encode("utf-8")

    sec_skills = json.dumps(
        {
            CODE_ROOT: {
                f"$0x{SEC_SKILLS:08x}": {
                    "characters": {
                        "lucia": {
                            "strength": 2,
                            "cardio": 2,
                            "focus": 2,
                            "healthBar": 60,
                            "staminaBar": 55,
                            "meleeBar": 45,
                            "focusBar": 50,
                            "specialMeter": 40,
                        },
                        "jason": {
                            "strength": 3,
                            "cardio": 2,
                            "focus": 2,
                            "healthBar": 65,
                            "staminaBar": 60,
                            "meleeBar": 60,
                            "focusBar": 45,
                            "specialMeter": 35,
                        },
                    }
                }
            }
        }
    ).encode("utf-8")
    sec_garage = json.dumps(
        {
            CODE_ROOT: {
                f"$0x{SEC_GARAGE:08x}": {
                    "vehicles": [
                        {"name": "Police '19 Buffalo", "garage": "Vice Beach Safehouse", "plate": "VCPD 01", "plateStyle": "Vice-Dale Police", "hasTracker": True, "bulletproofTires": False, "bulletproofWindows": False},
                        {"name": "Comet S2", "garage": "Vice Beach Safehouse", "plate": "LEONIDA", "plateStyle": "Vice Beach Sunset", "hasTracker": False, "bulletproofTires": False, "bulletproofWindows": False},
                        {"name": "Banshee GTS", "garage": "Downtown Garage", "plate": "DAMO 06", "plateStyle": "Midnight Black", "hasTracker": True, "bulletproofTires": False, "bulletproofWindows": False},
                        {"name": "Valiant Tempesta", "garage": "Downtown Garage", "plate": "FAST VI", "plateStyle": "Gold VIP", "hasTracker": True, "bulletproofTires": False, "bulletproofWindows": False},
                    ]
                }
            }
        }
    ).encode("utf-8")

    sec_cheats = json.dumps(
        {
            CODE_ROOT: {
                f"$0x{SEC_CHEATS:08x}": {
                    "preStoryEnabled": False,
                    "unlocked": ["max_health_armour", "lower_wanted"],
                }
            }
        }
    ).encode("utf-8")

    return JsavArchive.build_new(
        [
            (SEC_INV, sec_inv),
            (SEC_STATS, sec_stats),
            (SEC_LEDGER, sec_ledger),
            (SEC_SIMPLE, sec_simple),
            (SEC_PERSIST, sec_persist),
            (SEC_SPAWN, sec_spawn),
            (SEC_PED, sec_ped),
            (SEC_LOOKS, sec_looks),
            (SEC_SKILLS, sec_skills),
            (SEC_GARAGE, sec_garage),
            (SEC_CHEATS, sec_cheats),
        ]
    ).to_bytes()


def make_handler(state: ForgeState, shutdown_cb: Callable[[], None]):
    class ForgeHandler(BaseHTTPRequestHandler):
        def address_string(self) -> str:
            return self.client_address[0]

        def log_message(self, fmt: str, *args: Any) -> None:
            pass  # Keep console clean

        def end_headers(self) -> None:
            # The application is a local desktop tool. These headers reduce the risk of
            # cross-origin framing, MIME confusion, and script injection through imported saves.
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; connect-src 'self' blob: data: https://leonidapedia.wiki https://www.leonidapedia.wiki; object-src 'none'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'self'",
            )
            super().end_headers()

        def _check_local_request(self) -> bool:
            """Reject DNS-rebinding and cross-origin requests to the local control API."""
            allow_cloud = bool(getattr(self.server, "allow_cloud", False))
            host_header = self.headers.get("Host")
            parsed_host = None
            if not host_header:
                self.send_error(HTTPStatus.BAD_REQUEST, "Host header required")
                return False
            if host_header:
                try:
                    parsed_host = urllib.parse.urlsplit(f"//{host_header}")
                    hostname = (parsed_host.hostname or "").lower()
                    port = parsed_host.port or 80
                    if not allow_cloud:
                        is_loopback = hostname == "localhost"
                        is_allowed_lan = False
                        if hostname:
                            try:
                                ip_obj = ipaddress.ip_address(hostname)
                                is_loopback = is_loopback or ip_obj.is_loopback
                                if getattr(self.server, "allow_lan", False):
                                    is_allowed_lan = ip_obj.is_private or ip_obj.is_link_local
                            except ValueError:
                                pass
                        if not (is_loopback or is_allowed_lan) or port != self.server.server_port:
                            self.send_error(HTTPStatus.FORBIDDEN, "Local requests only")
                            return False
                except ValueError:
                    self.send_error(HTTPStatus.FORBIDDEN, "Invalid Host header")
                    return False

            origin = self.headers.get("Origin")
            if origin:
                try:
                    parsed_origin = urllib.parse.urlsplit(origin)
                    origin_host = (parsed_origin.hostname or "").lower()
                    default_port = 443 if parsed_origin.scheme == "https" else 80
                    origin_port = parsed_origin.port or default_port
                    host_name = (parsed_host.hostname or "").lower() if parsed_host else ""
                    host_port = (parsed_host.port or default_port) if parsed_host else default_port
                    valid_scheme = parsed_origin.scheme in ("http", "https") if allow_cloud else parsed_origin.scheme == "http"
                    port_ok = True if allow_cloud and parsed_host and parsed_host.port is None else (origin_port == host_port)
                    if (
                        not valid_scheme
                        or parsed_origin.username
                        or parsed_origin.password
                        or parsed_origin.path
                        or parsed_origin.query
                        or parsed_origin.fragment
                        or not parsed_host
                        or origin_host != host_name
                        or not port_ok
                    ):
                        self.send_error(HTTPStatus.FORBIDDEN, "Cross-origin requests are not allowed")
                        return False
                except ValueError:
                    self.send_error(HTTPStatus.FORBIDDEN, "Invalid Origin header")
                    return False

            if self.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
                self.send_error(HTTPStatus.FORBIDDEN, "Cross-site requests are not allowed")
                return False
            return True

        def _send_json(self, status: int, data: Any) -> None:
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

        def _send_bytes(self, status: int, content_type: str, data: bytes, download_name: Optional[str] = None) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                if download_name:
                    self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
                self.end_headers()
                self.wfile.write(data)
            except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
                pass

        def _read_json(self) -> Dict[str, Any]:
            content_type = self.headers.get_content_type()
            if content_type not in ("application/json", "application/x-json"):
                raise EditorError("Requests must use Content-Type: application/json")
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            if length > 64 * 1024 * 1024:
                raise EditorError("Request body too large")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise EditorError(f"Invalid JSON request body: {exc}") from exc
            if not isinstance(data, dict):
                raise EditorError("JSON request body must be an object")
            return data

        def do_GET(self) -> None:
            if not self._check_local_request():
                return
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            try:
                if path == "/api/diagnostics":
                    from . import diagnostics
                    result = {"windows": os.name == "nt", "xbox": None, "models": None,
                              "slots": diagnostics.inspect_workspace(state)}
                    try:
                        result["models"] = diagnostics.models(state.web_dir)
                    except (ValueError, KeyError, TypeError, OSError):
                        pass
                    if result["windows"]:
                        try:
                            info = check_xbox_app_environment()
                            result["xbox"] = {key:bool(info[key]) for key in
                                              ("xboxAppInstalled", "gamingServicesRunning")}
                        except (OSError, subprocess.SubprocessError):
                            pass
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/status":
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "app": APP_NAME,
                            "version": __version__,
                            "keysLoaded": state.keys is not None,
                            "keysFingerprint": state.keys.fingerprint() if state.keys else None,
                            "slots": state.backups.list_active_slots(),
                            "backupCount": len(state.backups.list_backups()),
                        },
                    )
                    return

                if path == "/healthz":
                    self._send_json(HTTPStatus.OK, {"ok": True, "app": APP_NAME, "version": __version__})
                    return

                if path == "/api/network-info":
                    cloud_on = bool(getattr(self.server, "allow_cloud", False))
                    lan_on = bool(getattr(self.server, "allow_lan", False)) and not cloud_on
                    ips = _get_lan_ipv4_addresses() if lan_on else []
                    urls = [f"http://{ip}:{self.server.server_port}" for ip in ips]
                    self._send_json(HTTPStatus.OK, {
                        "cloudMode": cloud_on,
                        "lanEnabled": lan_on,
                        "port": self.server.server_port,
                        "lanIps": ips,
                        "urls": urls,
                    })
                    return

                if path == "/api/slots":
                    self._send_json(HTTPStatus.OK, {"slots": state.backups.list_active_slots()})
                    return

                if path == "/api/damosmenu/presets":
                    self._send_json(HTTPStatus.OK, {"presets": state.list_presets()})
                    return

                if path == "/api/premium/status":
                    with state.lock:
                        self._send_json(HTTPStatus.OK, state.premium_codes.status())
                    return

                if path == "/api/updater/status":
                    self._send_json(HTTPStatus.OK, state.updater.status())
                    return

                if path == "/api/backups/compare":
                    with state.lock:
                        result = state.backups.compare_backups(query.get("first", [""])[0], query.get("second", [""])[0])
                    self._send_json(HTTPStatus.OK, result)
                    return

                if path == "/api/backups/verify":
                    with state.lock:
                        results = []
                        for rec in state.backups.list_backups():
                            try:
                                state.backups.read_backup(rec.backup_id)
                                results.append({"id": rec.backup_id, "ok": True})
                            except Exception:
                                results.append({"id": rec.backup_id, "ok": False})
                    self._send_json(HTTPStatus.OK, {"results": results})
                    return

                if path == "/api/backups":
                    slot_filter = query.get("slot", [None])[0]
                    recs = [asdict(r) for r in state.backups.list_backups(slot_filter)]
                    self._send_json(HTTPStatus.OK, {"backups": recs})
                    return

                m_slot = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)", path)
                if m_slot:
                    slot = m_slot.group(1)
                    archive, meta = state.load_archive(slot)
                    self._send_json(HTTPStatus.OK, {"meta": meta, "summary": summarize_save(archive)})
                    return

                m_stats = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)/stats", path)
                if m_stats:
                    slot = m_stats.group(1)
                    archive, _ = state.load_archive(slot)
                    q = query.get("q", [""])[0]
                    self._send_json(HTTPStatus.OK, read_stats(archive, q))
                    return

                m_sec = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)/section/(0x[0-9a-fA-F]+)", path)
                if m_sec:
                    slot, sec_hex = m_sec.group(1), m_sec.group(2)
                    archive, _ = state.load_archive(slot)
                    data = archive.get_section_json(int(sec_hex, 16))
                    self._send_json(HTTPStatus.OK, {"section": sec_hex, "data": data})
                    return

                if path == "/api/extract/path":
                    raw_p = query.get("path", [""])[0]
                    slot_h = query.get("slot", ["SARC0000"])[0]
                    fname, blob = state.extract_path_to_zip(raw_p, slot_h)
                    self._send_bytes(HTTPStatus.OK, "application/zip", blob, download_name=fname)
                    return

                m_exp = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)/export", path)
                if m_exp:
                    slot = m_exp.group(1)
                    fmt = query.get("format", ["xbox"])[0]
                    use_orig = query.get("original", ["0"])[0] in ("1", "true", "yes")
                    fname, ctype, blob = state.export_slot(slot, as_xbox_zip=(fmt != "jsav"), use_original=use_orig)
                    self._send_bytes(HTTPStatus.OK, ctype, blob, download_name=fname)
                    return

                if path == "/model-library.json" and (state.web_dir / "model-library.json").exists():
                    from .vehicle_download import library_index
                    self._send_json(HTTPStatus.OK, library_index(state.web_dir))
                    return

                # Static web UI
                rel = "index.html" if path in ("/", "") else path.lstrip("/")
                target = (state.web_dir / rel).resolve()
                if not target.is_relative_to(state.web_dir) or not target.is_file():
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
                    return
                ctype = {".js": "text/javascript", ".glb": "model/gltf-binary", ".json": "application/json"}.get(target.suffix.lower()) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                self._send_bytes(HTTPStatus.OK, ctype, target.read_bytes())
            except (AsavError, JsavError, EditorError, BackupError, XboxCloudError, UpdaterError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Server error: {exc}"})

        def do_POST(self) -> None:
            if not self._check_local_request():
                return
            path = urllib.parse.urlsplit(self.path).path
            try:
                body = self._read_json()

                if path in ("/api/models/download", "/api/models/install"):
                    from . import vehicle_download
                    if set(body) != {"vehicle", "config"}:
                        raise ValueError("Choose a catalogue vehicle and configuration.")
                    try:
                        index = vehicle_download.catalog(state.web_dir)
                        asset, filename = vehicle_download.select(index, body["vehicle"], body["config"])
                        if path.endswith("/install"):
                            added = vehicle_download.install(state.web_dir,body["vehicle"],asset)
                            self._send_json(HTTPStatus.OK, {"added":added})
                            return
                        data = vehicle_download.retrieve(asset)
                    except (LookupError, FileNotFoundError) as exc:
                        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Missing link for this vehicle or configuration."})
                        return
                    except vehicle_download.SourceError as exc:
                        self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                        return
                    self._send_bytes(HTTPStatus.OK, "model/gltf-binary", data, filename)
                    return

                if path == "/api/keys":
                    raw_text = body.get("content", "")
                    verify = bool(body.get("verify", True))
                    km = state.set_keys(raw_text, verify_game_fingerprint=verify)
                    self._send_json(HTTPStatus.OK, {"ok": True, "fingerprint": km.fingerprint()})
                    return

                if path == "/api/keys/fetch":
                    raw_bytes = fetch_official_key_file()
                    km = state.set_keys(raw_bytes, verify_game_fingerprint=True)
                    self._send_json(HTTPStatus.OK, {"ok": True, "fingerprint": km.fingerprint(), "source": KEYS_SOURCE_URL})
                    return

                if path == "/api/demo":
                    slot = body.get("slot", "SARC0000")
                    jsav = build_demo_jsav()
                    meta = state.import_raw_save(slot, jsav, source="demo", title="Day Release", percent=34.5)
                    archive, _ = state.load_archive(slot)
                    self._send_json(HTTPStatus.OK, {"meta": meta, "summary": summarize_save(archive)})
                    return

                if path == "/api/import":
                    filename = str(body.get("filename", "SARC0000.sav"))
                    encoded = body.get("dataB64", "")
                    if not isinstance(encoded, str) or len(encoded) > 90 * 1024 * 1024:
                        raise EditorError("Uploaded file payload is invalid or too large")
                    try:
                        data = base64.b64decode(encoded, validate=True)
                    except (ValueError, TypeError) as exc:
                        raise EditorError("Uploaded file is not valid Base64 data") from exc
                    if len(data) > MAX_IMPORT_FILE_BYTES:
                        raise EditorError("Uploaded file exceeds the 64 MiB import limit")
                    if data[:2] == b"PK":
                        extracted = import_xbox_zip(data)
                        imported = []
                        for slot_name, blobs in sorted(extracted.items()):
                            imported.append(state.import_raw_save(slot_name, blobs["save_data"], source="zip"))
                        self._send_json(HTTPStatus.OK, {"imported": imported})
                    elif data[:6] == RAR_MAGIC or filename.lower().endswith(".rar"):
                        extracted = import_xbox_rar(data)
                        imported = []
                        for slot_name, blobs in sorted(extracted.items()):
                            imported.append(state.import_raw_save(slot_name, blobs["save_data"], source="rar"))
                        self._send_json(HTTPStatus.OK, {"imported": imported})
                    else:
                        stem = Path(filename).stem
                        slot_name = stem if re.fullmatch(r"SARC[0-9]{4}", stem) else "SARC0000"
                        meta = state.import_raw_save(slot_name, data, source="file")
                        self._send_json(HTTPStatus.OK, {"imported": [meta]})
                    return

                if path == "/api/discover/local":
                    found = discover_local_saves()
                    self._send_json(HTTPStatus.OK, {"saves": found})
                    return

                if path == "/api/discover/xbox":
                    env_info = check_xbox_app_environment()
                    self._send_json(HTTPStatus.OK, env_info)
                    return

                if path == "/api/xbox/open":
                    self._send_json(HTTPStatus.OK, launch_xbox_app())
                    return

                if path == "/api/import/path":
                    target_path = Path(str(body.get("path", ""))).resolve()
                    if not target_path.is_file():
                        raise EditorError("Save file no longer exists on disk")
                    if target_path.stat().st_size > MAX_IMPORT_FILE_BYTES:
                        raise EditorError("Save file exceeds the 64 MiB import limit")
                    data = target_path.read_bytes()
                    if data[:2] == b"PK":
                        extracted = import_xbox_zip(data)
                        imported = []
                        for slot_name, blobs in sorted(extracted.items()):
                            imported.append(state.import_raw_save(slot_name, blobs["save_data"], source="auto_scan"))
                        self._send_json(HTTPStatus.OK, {"imported": imported})
                    elif data[:6] == RAR_MAGIC or target_path.suffix.lower() == ".rar":
                        extracted = import_xbox_rar(data)
                        imported = []
                        for slot_name, blobs in sorted(extracted.items()):
                            imported.append(state.import_raw_save(slot_name, blobs["save_data"], source="auto_scan"))
                        self._send_json(HTTPStatus.OK, {"imported": imported})
                    else:
                        slot_name = str(body.get("slot") or "SARC0000")
                        if not re.fullmatch(r"SARC[0-9]{4}", slot_name):
                            slot_name = "SARC0000"
                        title = str(body.get("mission") or "Story Save")
                        pct = float(body.get("percent") or 0.0)
                        meta = state.import_raw_save(
                            slot_name,
                            data,
                            source="auto_scan",
                            title=title,
                            percent=pct,
                            source_path=str(target_path),
                        )
                        self._send_json(HTTPStatus.OK, {"imported": [meta]})
                    return

                m_edit = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)/edit", path)
                if m_edit:
                    slot = m_edit.group(1)
                    res = state.apply_edits(slot, body)
                    self._send_json(HTTPStatus.OK, res)
                    return

                m_mission = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)/mission", path)
                if m_mission:
                    slot = m_mission.group(1)
                    jsav_bytes, meta = state.backups.load_active_slot(slot)
                    mission_name = str(body.get("mission", "")).strip()[:100]
                    if not mission_name:
                        raise EditorError("Mission name cannot be empty")
                    pct = float(body.get("percent", meta.get("percent", 0.0)))
                    if not (0.0 <= pct <= 100.0):
                        raise EditorError("Completion percentage must be between 0 and 100")
                    is_auto = meta.get("saveType") == "Autosave"
                    meta["mission"] = mission_name
                    meta["title"] = f"(Autosave) {mission_name}" if is_auto else mission_name
                    meta["percent"] = round(pct, 1)
                    meta["updatedAt"] = utc_now_iso()
                    state.backups.save_active_slot(slot, jsav_bytes, meta)
                    self._send_json(HTTPStatus.OK, {"meta": meta})
                    return

                m_saveback = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)/saveback", path)
                if m_saveback:
                    slot = m_saveback.group(1)
                    res = state.save_ready_package_to_disk(slot)
                    self._send_json(HTTPStatus.OK, res)
                    return

                m_open_dir = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)/open-folder", path)
                if m_open_dir:
                    slot = m_open_dir.group(1)
                    out_dir = state.data_dir / "ready_to_send" / slot
                    out_dir.mkdir(parents=True, exist_ok=True)
                    if os.name == "nt":
                        subprocess.Popen(["explorer.exe", str(out_dir)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    self._send_json(HTTPStatus.OK, {"opened": str(out_dir)})
                    return

                m_restore = re.fullmatch(r"/api/slot/([A-Za-z0-9._-]+)/restore", path)
                if m_restore:
                    slot = m_restore.group(1)
                    with state.lock:
                        _, meta = state.backups.load_active_slot(slot)
                        original_id = meta.get("originalBackupId")
                        rec, orig_bytes = state.backups.restore_original(slot, original_id)
                        meta["updatedAt"] = utc_now_iso()
                        meta["sha256"] = sha256_hex(orig_bytes)
                        meta["size"] = len(orig_bytes)
                        state.backups.save_active_slot(slot, orig_bytes, meta)
                    archive = JsavArchive.parse(orig_bytes)
                    self._send_json(
                        HTTPStatus.OK,
                        {"restored": asdict(rec), "meta": meta, "summary": summarize_save(archive)},
                    )
                    return

                if path == "/api/cloud/list":
                    from .native_cloud.adapter import snapshot
                    with state.lock:
                        state.native_slots = {}
                        tag, folder, slots = snapshot(state.data_dir / "native-cloud")
                        state.native_slots = slots
                    self._send_json(HTTPStatus.OK, {"gamertag": tag, "slots": [{k:v for k,v in item.items() if k not in ("path", "folder", "container")} for item in slots.values()]})
                    return
                if path == "/api/cloud/logout":
                    with state.lock:
                        state.native_slots = {}
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    return
                if path == "/api/cloud/download":
                    with state.lock:
                        item = getattr(state, "native_slots", {}).get(str(body.get("slot", "")))
                        if not item:
                            raise EditorError("Connect to Xbox and select a downloaded slot first")
                        meta = state.import_raw_save(item["slot"], Path(item["path"]).read_bytes(), source="native_cloud_snapshot")
                    self._send_json(HTTPStatus.OK, {"meta": meta})
                    return
                if path == "/api/cloud/upload":
                    from .native_cloud.adapter import upload_slot
                    slot = str(body.get("slot", "")).strip()
                    if not slot:
                        raise EditorError("Load a save slot first")
                    with state.lock:
                        if state.keys is None:
                            raise EditorError("Encryption keys are not loaded yet. Open Xbox Cloud Saves -> Load Keys first.")
                        item = getattr(state, "native_slots", {}).get(slot)
                        if not item or not item.get("folder") or not item.get("container"):
                            raise EditorError(f"Slot {slot} was not downloaded from Xbox Cloud in this session. Connect to Xbox & Download Saves first.")
                        jsav_bytes, meta = state.backups.load_active_slot(slot)
                        tpl = base64.b64decode(meta["templateHeaderB64"]) if meta.get("templateHeaderB64") else None
                        asav_bytes = encode_asav(
                            jsav_bytes,
                            state.keys,
                            slot=slot,
                            title=meta.get("title", "Story Save"),
                            percent=float(meta.get("percent", 0.0)),
                            platform=PLATFORM_XBOX,
                            template_header=tpl,
                        )
                        src_folder = item["folder"]
                        container_name = item["container"]
                    result = upload_slot(state.data_dir / "native-cloud", slot, asav_bytes, src_folder, container_name)
                    with state.lock:
                        if result.get("slots"):
                            state.native_slots = result["slots"]
                    self._send_json(HTTPStatus.OK, {
                        "ok": True,
                        "slot": slot,
                        "gamertag": result.get("gamertag", ""),
                        "verified": bool(result.get("verified")),
                        "backupFolder": result.get("backupFolder", ""),
                    })
                    return
                if path == "/api/cloud/delete":
                    raise EditorError("Cloud deletions are disabled for safety; delete saves inside GTA VI instead.")

                if path == "/api/damosmenu/presets":
                    entry = state.save_preset(
                        str(body.get("name", "")),
                        str(body.get("description", "")),
                        body.get("payload") or {},
                    )
                    self._send_json(HTTPStatus.OK, {"preset": entry})
                    return

                if path == "/api/damosmenu/presets/delete":
                    ok = state.delete_preset(str(body.get("id", "")))
                    self._send_json(HTTPStatus.OK, {"deleted": ok})
                    return

                if path == "/api/premium/unlock":
                    with state.lock:
                        res = state.premium_codes.unlock(str(body.get("code", "")))
                    self._send_json(HTTPStatus.OK, res)
                    return

                if path == "/api/premium/lock":
                    with state.lock:
                        res = state.premium_codes.lock()
                    self._send_json(HTTPStatus.OK, res)
                    return

                if path == "/api/updater/config":
                    if getattr(self.server, "allow_cloud", False):
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Disabled in hosted cloud mode"})
                        return
                    cfg = state.updater.save_config(
                        str(body.get("manifestUrl", "")),
                        bool(body.get("autoUpdateOnStartup", True)),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "config": cfg, "status": state.updater.status()})
                    return

                if path == "/api/updater/check":
                    override = str(body.get("manifestUrl", "")).strip() or None
                    info = state.updater.check_for_update(override_url=override)
                    self._send_json(HTTPStatus.OK, info)
                    return

                if path == "/api/updater/apply":
                    if getattr(self.server, "allow_cloud", False):
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Disabled in hosted cloud mode"})
                        return
                    override = str(body.get("manifestUrl", "")).strip() or None
                    force = bool(body.get("force", False))
                    res = state.updater.apply_update(override_url=override, force=force)
                    self._send_json(HTTPStatus.OK, res)
                    if res.get("updated") and not bool(body.get("noRestart", False)):
                        def _relaunch() -> None:
                            import sys
                            time.sleep(0.4)
                            try:
                                subprocess.Popen(
                                    [sys.executable, "-m", "forge.server"],
                                    cwd=str(state.web_dir.parent),
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                )
                            except Exception:
                                pass
                            shutdown_cb()
                        threading.Thread(target=_relaunch, daemon=True).start()
                    return

                if path == "/api/quit":
                    if getattr(self.server, "allow_cloud", False):
                        self._send_json(HTTPStatus.FORBIDDEN, {"error": "Disabled in hosted cloud mode"})
                        return
                    self._send_json(HTTPStatus.OK, {"ok": True})
                    threading.Thread(target=shutdown_cb, daemon=True).start()
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown API endpoint"})
            except (AsavError, JsavError, EditorError, BackupError, XboxCloudError, UpdaterError, ValueError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Server error: {exc}"})

    return ForgeHandler


def _get_lan_ipv4_addresses() -> list[str]:
    import socket
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 80))
            primary = s.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in ips:
                try:
                    obj = ipaddress.ip_address(ip)
                    if obj.is_private:
                        ips.append(ip)
                except ValueError:
                    pass
    except OSError:
        pass
    return ips


def create_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    data_dir: Optional[Path] = None,
    web_dir: Optional[Path] = None,
    allow_lan: bool = False,
    allow_cloud: bool = False,
) -> tuple[ThreadingHTTPServer, ForgeState]:
    # Binding to non-loopback interfaces is only enabled when explicitly opting in via --lan or --cloud.
    host_name = str(host).strip().strip("[]")
    if (allow_lan or allow_cloud) and host_name in ("127.0.0.1", "localhost", "0.0.0.0", ""):
        host = "0.0.0.0"
        host_name = "0.0.0.0"
    elif not allow_cloud:
        try:
            loopback_host = host_name.lower() == "localhost" or ipaddress.ip_address(host_name).is_loopback
        except ValueError:
            loopback_host = False
        if not loopback_host:
            raise ValueError("The save editor may only bind to localhost / a loopback address")

    project_root = Path(__file__).resolve().parent.parent
    d_dir = Path(data_dir) if data_dir else project_root / "workspace_data"
    w_dir = Path(web_dir) if web_dir else project_root / "web"
    state = ForgeState(d_dir, w_dir)
    server_holder: list[ThreadingHTTPServer] = []

    def _shutdown() -> None:
        time.sleep(0.15)
        if server_holder:
            server_holder[0].shutdown()

    handler = make_handler(state, _shutdown)
    httpd = ThreadingHTTPServer((host, port), handler)
    httpd.allow_lan = bool(allow_lan)  # type: ignore[attr-defined]
    httpd.allow_cloud = bool(allow_cloud)  # type: ignore[attr-defined]
    httpd.daemon_threads = True
    httpd.block_on_close = False
    server_holder.append(httpd)
    return httpd, state


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} local web server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--open", action="store_true", help="Open the UI in the default browser")
    parser.add_argument("--lan", action="store_true", help="Allow access from phones/tablets on the same local Wi-Fi")
    parser.add_argument("--cloud", action="store_true", help="Run in hosted cloud web-app mode (Render/Railway/Fly.io)")
    parser.add_argument("--data-dir", default=None)
    args = parser.parse_args(argv)

    cloud_mode = bool(args.cloud) or os.environ.get("DAMOS_CLOUD_MODE", "").strip().lower() in ("1", "true", "yes")
    port = int(os.environ.get("PORT", args.port)) if cloud_mode and args.port == DEFAULT_PORT else args.port
    host = "0.0.0.0" if cloud_mode else args.host

    httpd, state = create_server(
        host,
        port,
        data_dir=Path(args.data_dir) if args.data_dir else None,
        allow_lan=bool(args.lan),
        allow_cloud=cloud_mode,
    )

    def _auto_fetch_keys_bg() -> None:
        if state.keys is not None:
            return
        try:
            raw_bytes = fetch_official_key_file()
            state.set_keys(raw_bytes, verify_game_fingerprint=True)
        except Exception:
            pass

    if port != 0:
        threading.Thread(target=_auto_fetch_keys_bg, daemon=True).start()

        if not cloud_mode:
            def _auto_update_bg() -> None:
                try:
                    cfg = state.updater.load_config()
                    if cfg.get("manifestUrl") and cfg.get("autoUpdateOnStartup"):
                        res = state.updater.apply_update()
                        if res.get("updated"):
                            import sys
                            print(f"Auto-updated to v{res['toVersion']} ({res['filesUpdated']} files) — restarting...", flush=True)
                            subprocess.Popen(
                                [sys.executable, "-m", "forge.server"],
                                cwd=str(state.web_dir.parent),
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            )
                            httpd.shutdown()
                except Exception:
                    pass

            threading.Thread(target=_auto_update_bg, daemon=True).start()

    url = f"http://{host}:{httpd.server_port}"
    print(f"{APP_NAME} v{__version__} running at {url}" + (" (cloud mode)" if cloud_mode else ""), flush=True)
    if args.open and not cloud_mode:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
