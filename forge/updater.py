"""Live auto-updater for Damo's Game Save Editor.

Supports both:
  1. A simple JSON manifest URL (`version.json`):
     {"version": "1.0.1", "downloadUrl": "https://.../app.zip", "sha256": "...", "notes": "..."}
  2. A GitHub Releases API URL:
     https://api.github.com/repos/<owner>/<repo>/releases/latest

Applies updates safely to `forge/` and `web/` while preserving `workspace_data/`
(all user saves, backups, encryption keys, and premium codes stay untouched).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import stat
import time
import urllib.error
import urllib.request
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from . import APP_NAME, __version__
from .backups import atomic_write_bytes


class UpdaterError(RuntimeError):
    """Raised when checking, verifying, or applying an update fails."""


def parse_version(ver: str) -> Tuple[int, ...]:
    """Parse a semantic version like 'v1.2.3' into a comparable int tuple (1, 2, 3)."""
    cleaned = re.sub(r"^v", "", str(ver or "").strip(), flags=re.I)
    parts = re.findall(r"\d+", cleaned)
    return tuple(int(p) for p in parts) if parts else (0,)


def is_newer_version(remote_ver: str, current_ver: str = __version__) -> bool:
    return parse_version(remote_ver) > parse_version(current_ver)


MAX_UPDATE_DOWNLOAD_BYTES = 256 * 1024 * 1024
MAX_UPDATE_ENTRY_BYTES = 64 * 1024 * 1024
MAX_UPDATE_EXPANDED_BYTES = 512 * 1024 * 1024


def validate_update_url(url: str) -> str:
    """Allow HTTPS feeds, or exact loopback HTTP URLs for local development only."""
    value = str(url or "").strip()
    try:
        parsed = urllib.parse.urlsplit(value)
        hostname = (parsed.hostname or "").lower()
        # Accessing .port validates malformed and out-of-range port values.
        _ = parsed.port
    except ValueError as exc:
        raise UpdaterError("Update URL is invalid") from exc
    if (
        not value
        or parsed.username
        or parsed.password
        or parsed.fragment
        or not parsed.netloc
        or not hostname
    ):
        raise UpdaterError("Update URL must be a valid HTTPS URL")
    if parsed.scheme == "https":
        return value
    if parsed.scheme == "http" and hostname in ("localhost", "127.0.0.1", "::1"):
        return value
    raise UpdaterError("Update URL must use HTTPS (HTTP is allowed only for exact localhost addresses)")


def _http_get_bytes(url: str, timeout: float = 15.0) -> bytes:
    url = validate_update_url(url)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"DamosGameSaveEditor/{__version__}",
            "Accept": "application/vnd.github+json, application/json, */*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(MAX_UPDATE_DOWNLOAD_BYTES + 1)
            if len(data) > MAX_UPDATE_DOWNLOAD_BYTES:
                raise UpdaterError("Update download exceeds the 256 MiB safety limit")
            return data
    except urllib.error.URLError as exc:
        raise UpdaterError(f"Could not reach update server: {exc.reason}") from exc
    except UpdaterError:
        raise
    except Exception as exc:
        raise UpdaterError(f"Update download failed: {exc}") from exc


def parse_manifest(raw_bytes: bytes) -> Dict[str, Any]:
    """Parse either a custom version.json manifest or a GitHub Releases latest JSON response."""
    try:
        doc = json.loads(raw_bytes.decode("utf-8-sig"))
    except ValueError as exc:
        raise UpdaterError(f"Invalid update manifest JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise UpdaterError("Update manifest must be a JSON object")

    # GitHub Releases API shape
    if "tag_name" in doc and "assets" in doc:
        version = str(doc.get("tag_name", "")).lstrip("vV").strip()
        download_url = ""
        for asset in doc.get("assets") or []:
            name = str(asset.get("name", "")).lower()
            if name.endswith(".zip") and asset.get("browser_download_url"):
                download_url = str(asset["browser_download_url"])
                break
        if not version or not download_url:
            raise UpdaterError("GitHub release is missing a tag_name or .zip asset")
        return {
            "version": version,
            "downloadUrl": validate_update_url(download_url),
            "sha256": None,
            "notes": str(doc.get("body") or "").strip()[:1000],
            "publishedAt": doc.get("published_at"),
        }

    # Standard version.json shape
    version = str(doc.get("version", "")).lstrip("vV").strip()
    download_url = str(doc.get("downloadUrl", "")).strip()
    if not version or not download_url:
        raise UpdaterError("Manifest must include 'version' and 'downloadUrl'")
    return {
        "version": version,
        "downloadUrl": validate_update_url(download_url),
        "sha256": str(doc.get("sha256") or "").strip().lower() or None,
        "notes": str(doc.get("notes") or "").strip()[:1000],
        "publishedAt": doc.get("publishedAt"),
    }


DEFAULT_MANIFEST_URL = "https://api.github.com/repos/damorfc/damos-game-save-editor/releases/latest"


class LiveUpdater:
    """Manages update configuration, remote checks, and safe in-place ZIP updates."""

    PROTECTED_PREFIXES = ("workspace_data/", "update_config.json")
    UPDATABLE_PREFIXES = ("forge/", "web/", "LICENSE", "README.md", "DamosViceStudio.exe")

    def __init__(self, app_root: Path):
        self.app_root = Path(app_root).resolve()
        self.config_path = self.app_root / "update_config.json"
        self.last_check: Optional[Dict[str, Any]] = None
        self._ensure_config()

    def _ensure_config(self) -> None:
        if not self.config_path.exists():
            default_cfg = {
                "manifestUrl": DEFAULT_MANIFEST_URL,
                "autoUpdateOnStartup": True,
                "channel": "stable",
            }
            atomic_write_bytes(self.config_path, json.dumps(default_cfg, indent=2).encode("utf-8"))

    def load_config(self) -> Dict[str, Any]:
        self._ensure_config()
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict):
                return {
                    "manifestUrl": str(data.get("manifestUrl", DEFAULT_MANIFEST_URL)).strip(),
                    "autoUpdateOnStartup": bool(data.get("autoUpdateOnStartup", True)),
                    "channel": str(data.get("channel", "stable")),
                }
        except (ValueError, OSError):
            pass
        return {"manifestUrl": DEFAULT_MANIFEST_URL, "autoUpdateOnStartup": True, "channel": "stable"}

    def save_config(self, manifest_url: str, auto_update: bool = True) -> Dict[str, Any]:
        url = str(manifest_url or "").strip()
        if url:
            url = validate_update_url(url)
        cfg = {
            "manifestUrl": url,
            "autoUpdateOnStartup": bool(auto_update),
            "channel": "stable",
        }
        atomic_write_bytes(self.config_path, json.dumps(cfg, indent=2).encode("utf-8"))
        return cfg

    def status(self) -> Dict[str, Any]:
        cfg = self.load_config()
        return {
            "app": APP_NAME,
            "currentVersion": __version__,
            "manifestUrl": cfg["manifestUrl"],
            "autoUpdateOnStartup": cfg["autoUpdateOnStartup"],
            "configured": bool(cfg["manifestUrl"]),
            "lastCheck": self.last_check,
        }

    def check_for_update(self, *, override_url: Optional[str] = None) -> Dict[str, Any]:
        cfg = self.load_config()
        url = (override_url or cfg["manifestUrl"]).strip()
        if not url:
            raise UpdaterError("No update feed URL configured yet (paste your GitHub Releases or version.json URL)")
        raw = _http_get_bytes(url, timeout=10.0)
        manifest = parse_manifest(raw)
        avail = is_newer_version(manifest["version"], __version__)
        result = {
            "checkedAt": int(time.time()),
            "currentVersion": __version__,
            "latestVersion": manifest["version"],
            "updateAvailable": avail,
            "downloadUrl": manifest["downloadUrl"],
            "sha256": manifest["sha256"],
            "notes": manifest["notes"],
        }
        self.last_check = result
        return result

    def apply_update(self, *, override_url: Optional[str] = None, force: bool = False) -> Dict[str, Any]:
        info = self.check_for_update(override_url=override_url)
        if not info["updateAvailable"] and not force:
            return {
                "updated": False,
                "message": f"Already up to date (v{__version__})",
                "info": info,
            }

        zip_bytes = _http_get_bytes(info["downloadUrl"], timeout=60.0)
        actual_sha = hashlib.sha256(zip_bytes).hexdigest().lower()
        if info.get("sha256") and actual_sha != info["sha256"]:
            raise UpdaterError(f"Update SHA-256 mismatch (expected {info['sha256'][:12]}..., got {actual_sha[:12]}...)")

        try:
            zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
        except zipfile.BadZipFile as exc:
            raise UpdaterError("Downloaded update file is not a valid ZIP archive") from exc

        # Detect optional single top-level folder (e.g. DamosGameSaveEditor/)
        names = [n.replace("\\", "/") for n in zf.namelist() if not n.endswith("/")]
        if not names:
            raise UpdaterError("Update archive is empty")

        prefix = ""
        first_segs = {n.split("/", 1)[0] for n in names if "/" in n}
        if len(first_segs) == 1 and all(n.startswith(next(iter(first_segs)) + "/") for n in names):
            prefix = next(iter(first_segs)) + "/"

        # Stage and validate every target path before touching disk
        staged: list[tuple[str, bytes]] = []
        seen_paths: set[str] = set()
        expanded_total = 0
        for info in zf.infolist():
            raw_name = info.filename
            norm = raw_name.replace("\\", "/")
            if norm.endswith("/"):
                continue
            rel = norm[len(prefix):] if prefix and norm.startswith(prefix) else norm
            parts = Path(rel).parts
            if (
                not rel
                or rel.startswith("/")
                or ".." in parts
                or "\\" in rel
                or ":" in rel
                or (info.flag_bits & 0x1)
                or stat.S_ISLNK(info.external_attr >> 16)
            ):
                raise UpdaterError(f"Unsafe path or unsupported entry in update archive: {raw_name}")
            if rel in seen_paths:
                raise UpdaterError(f"Duplicate path in update archive: {rel}")
            seen_paths.add(rel)
            if info.file_size < 0 or info.file_size > MAX_UPDATE_ENTRY_BYTES:
                raise UpdaterError(f"Update entry exceeds the 64 MiB safety limit: {rel}")
            expanded_total += info.file_size
            if expanded_total > MAX_UPDATE_EXPANDED_BYTES:
                raise UpdaterError("Update archive expands beyond the 512 MiB safety limit")
            if any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in self.PROTECTED_PREFIXES):
                continue
            if not any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in self.UPDATABLE_PREFIXES):
                continue
            dest = (self.app_root / rel).resolve()
            if not dest.is_relative_to(self.app_root):
                raise UpdaterError(f"Path escape rejected: {raw_name}")
            staged.append((rel, zf.read(info)))

        if not staged:
            raise UpdaterError("Update archive contained no updatable app files (forge/ or web/)")

        # Write all updated files atomically
        updated_files = 0
        for rel, content in staged:
            dest = self.app_root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(dest, content)
            updated_files += 1

        return {
            "updated": True,
            "fromVersion": __version__,
            "toVersion": info["latestVersion"],
            "filesUpdated": updated_files,
            "sha256": actual_sha,
            "restartRequired": True,
            "notes": info.get("notes", ""),
        }
