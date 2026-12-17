"""Automatic SHA-256 verified backup and restore manager for Xbox VI Forge."""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional


SAFE_SLOT_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class BackupError(RuntimeError):
    """Raised when a backup or restore operation fails validation."""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Write bytes atomically via a temporary sibling file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.02 * (2 ** attempt))
    finally:
        tmp.unlink(missing_ok=True)


@dataclass
class BackupRecord:
    backup_id: str
    slot: str
    label: str
    created_at: str
    sha256: str
    size: int
    is_original: bool = False
    source: str = "local"


class BackupManager:
    """Manages immutable original snapshots and timestamped pre-edit backups."""

    def __init__(self, root: Path | str):
        self.root = Path(root).resolve()
        self.backups_dir = self.root / "backups"
        self.slots_dir = self.root / "slots"
        self.index_path = self.backups_dir / "index.json"
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self.slots_dir.mkdir(parents=True, exist_ok=True)

    def _validate_slot(self, slot: str) -> str:
        if not slot or not SAFE_SLOT_RE.fullmatch(slot):
            raise BackupError(f"Invalid slot name: {slot!r}")
        return slot

    def _load_index(self) -> List[Dict]:
        if not self.index_path.exists():
            return []
        try:
            raw = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return []
        if not isinstance(raw, list):
            return []

        # A damaged or manually edited index should not prevent the app from opening.
        clean: List[Dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            try:
                backup_id = item.get("backup_id")
                slot = item.get("slot")
                label = item.get("label", "Backup")
                created_at = item.get("created_at", "")
                digest = item.get("sha256")
                size = item.get("size")
                if (
                    not isinstance(backup_id, str)
                    or not SAFE_SLOT_RE.fullmatch(backup_id)
                    or not isinstance(slot, str)
                    or not SAFE_SLOT_RE.fullmatch(slot)
                    or not isinstance(digest, str)
                    or not re.fullmatch(r"[0-9a-fA-F]{64}", digest)
                    or not isinstance(size, int)
                    or size <= 0
                ):
                    continue
                rec = BackupRecord(
                    backup_id=backup_id,
                    slot=slot,
                    label=str(label)[:120],
                    created_at=str(created_at),
                    sha256=digest.lower(),
                    size=size,
                    is_original=bool(item.get("is_original", False)),
                    source=str(item.get("source", "local"))[:40],
                )
                clean.append(asdict(rec))
            except (TypeError, ValueError):
                continue
        return clean

    def _save_index(self, records: List[Dict]) -> None:
        payload = json.dumps(records, indent=2, ensure_ascii=False).encode("utf-8")
        atomic_write_bytes(self.index_path, payload)

    def _blob_path(self, backup_id: str) -> Path:
        if not SAFE_SLOT_RE.fullmatch(backup_id):
            raise BackupError(f"Invalid backup ID: {backup_id!r}")
        candidate = (self.backups_dir / f"{backup_id}.bin").resolve()
        if not candidate.is_relative_to(self.backups_dir):
            raise BackupError("Backup path escapes backups directory")
        return candidate

    def create_backup(
        self,
        slot: str,
        data: bytes,
        *,
        label: str = "Pre-edit snapshot",
        is_original: bool = False,
        source: str = "local",
    ) -> BackupRecord:
        slot = self._validate_slot(slot)
        if not data:
            raise BackupError("Cannot back up empty save data")

        digest = sha256_hex(data)
        records = self._load_index()

        # Deduplicate identical original backups for the same slot
        if is_original:
            for item in records:
                if item["slot"] == slot and item["is_original"] and item["sha256"] == digest:
                    if self._blob_path(item["backup_id"]).exists():
                        return BackupRecord(**item)

        backup_id = f"{slot[:35]}_{int(time.time())}_{uuid.uuid4().hex[:8]}"
        atomic_write_bytes(self._blob_path(backup_id), data)

        rec = BackupRecord(
            backup_id=backup_id,
            slot=slot,
            label=label,
            created_at=utc_now_iso(),
            sha256=digest,
            size=len(data),
            is_original=is_original,
            source=source,
        )
        records.insert(0, asdict(rec))
        self._save_index(records)
        return rec

    def list_backups(self, slot: Optional[str] = None) -> List[BackupRecord]:
        records = [BackupRecord(**r) for r in self._load_index()]
        if slot is not None:
            self._validate_slot(slot)
            records = [r for r in records if r.slot == slot]
        return records

    def read_backup(self, backup_id: str) -> bytes:
        records = self._load_index()
        match = next((r for r in records if r["backup_id"] == backup_id), None)
        if match is None:
            raise BackupError(f"Backup not found: {backup_id}")

        blob_path = self._blob_path(backup_id)
        if not blob_path.exists():
            raise BackupError(f"Backup file missing on disk: {backup_id}")

        data = blob_path.read_bytes()
        if sha256_hex(data) != match["sha256"]:
            raise BackupError(f"Backup integrity check failed (SHA-256 mismatch): {backup_id}")
        return data

    def compare_backups(self, first: str, second: str) -> Dict:
        """Read-only byte comparison of two verified snapshots."""
        a, b = self.read_backup(first), self.read_backup(second)
        overlap = min(len(a), len(b))
        changed = sum(x != y for x, y in zip(a, b))
        return {"firstSize": len(a), "secondSize": len(b),
                "overlap": overlap, "changedBytes": changed,
                "extraBytes": abs(len(a)-len(b)), "identical": a == b}

    def restore_original(self, slot: str, backup_id: Optional[str] = None) -> tuple[BackupRecord, bytes]:
        """Restore the original snapshot for a slot, optionally selecting its active import ID.

        When a different save is imported into an already-used slot, that import gets its own
        immutable original backup. Callers should pass the active slot metadata's
        ``originalBackupId`` so Restore Original never rolls back to an unrelated older import.
        """
        slot = self._validate_slot(slot)
        originals = [r for r in self.list_backups(slot) if r.is_original]
        if not originals:
            raise BackupError(f"No original backup recorded for slot {slot}")
        if backup_id:
            rec = next((r for r in originals if r.backup_id == backup_id), None)
            if rec is None:
                raise BackupError(f"Original backup {backup_id!r} does not belong to slot {slot}")
        else:
            rec = originals[0]  # Most recently imported original for this slot
        return rec, self.read_backup(rec.backup_id)

    def save_active_slot(self, slot: str, data: bytes, meta: Optional[Dict] = None) -> Path:
        slot = self._validate_slot(slot)
        slot_file = self.slots_dir / f"{slot}.sav"
        atomic_write_bytes(slot_file, data)
        if meta is not None:
            meta_file = self.slots_dir / f"{slot}.meta.json"
            atomic_write_bytes(meta_file, json.dumps(meta, indent=2).encode("utf-8"))
        return slot_file

    def load_active_slot(self, slot: str) -> tuple[bytes, Dict]:
        slot = self._validate_slot(slot)
        slot_file = self.slots_dir / f"{slot}.sav"
        if not slot_file.exists():
            raise BackupError(f"Slot not loaded in workspace: {slot}")
        meta_file = self.slots_dir / f"{slot}.meta.json"
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
        except (ValueError, OSError) as exc:
            raise BackupError(f"Slot metadata is damaged for {slot}: {exc}") from exc
        if not isinstance(meta, dict):
            raise BackupError(f"Slot metadata is invalid for {slot}")
        return slot_file.read_bytes(), meta

    def list_active_slots(self) -> List[Dict]:
        out: List[Dict] = []
        for meta_file in sorted(self.slots_dir.glob("*.meta.json")):
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                if isinstance(meta, dict) and isinstance(meta.get("slot"), str) and SAFE_SLOT_RE.fullmatch(meta["slot"]):
                    out.append(meta)
            except (ValueError, OSError):
                continue
        return out
