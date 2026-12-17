"""1-click release builder for Damo's Game Save Editor live auto-updates.

Usage:
    python -m forge.publish_release --version 1.0.1 --url "https://.../DamosGameSaveEditor-v1.0.1-win64.zip" --notes "Added new features"
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import time
import zipfile
from pathlib import Path


def bump_version(root: Path, new_version: str) -> None:
    init_py = root / "forge" / "__init__.py"
    txt = init_py.read_text(encoding="utf-8")
    updated = re.sub(r'__version__\s*=\s*"[^"]+"', f'__version__ = "{new_version}"', txt)
    init_py.write_text(updated, encoding="utf-8")


def build_release(root: Path, version: str, download_url: str, notes: str) -> tuple[Path, Path, str]:
    dist_root = root / "dist"
    pkg_dir = dist_root / "DamosGameSaveEditor"
    zip_name = f"DamosGameSaveEditor-v{version}-win64.zip"
    zip_path = dist_root / zip_name

    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    pkg_dir.mkdir(parents=True, exist_ok=True)

    def ignore_junk(_src: str, names: list[str]) -> list[str]:
        return [n for n in names if n == "__pycache__" or n.endswith(".pyc")]

    for fname in (
        "Damo's Game Save Editor.exe",
        "Start Damo's Game Save Editor.bat",
        "update_config.json",
        "LICENSE",
        "README.md",
    ):
        src_f = root / fname
        if src_f.exists():
            shutil.copy2(src_f, pkg_dir / fname)

    shutil.copytree(root / "tests", pkg_dir / "tests", ignore=ignore_junk)
    shutil.copytree(root / "forge", pkg_dir / "forge", ignore=ignore_junk)
    shutil.copytree(root / "web", pkg_dir / "web", ignore=ignore_junk)
    shutil.copytree(root / "runtime" / "python", pkg_dir / "runtime" / "python", ignore=ignore_junk)

    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for dirpath, _dirs, files in os.walk(pkg_dir):
            for fn in files:
                full = Path(dirpath) / fn
                zf.write(full, str(full.relative_to(dist_root)))

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest().lower()
    manifest = {
        "version": version,
        "downloadUrl": download_url or f"https://YOUR_HOST/{zip_name}",
        "sha256": sha,
        "notes": notes,
        "publishedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    manifest_path = dist_root / "version.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return zip_path, manifest_path, sha


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a live-update release ZIP and version.json manifest.")
    parser.add_argument("--version", required=True, help="New version number, e.g. 1.0.1")
    parser.add_argument("--url", default="", help="Public HTTPS download URL where you will upload the ZIP")
    parser.add_argument("--notes", default="New features and improvements.", help="Short release notes")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    ver = args.version.strip().lstrip("vV")
    bump_version(root, ver)
    zip_path, manifest_path, sha = build_release(root, ver, args.url.strip(), args.notes.strip())
    print(f"[OK] Built release v{ver}")
    print(f"  ZIP:      {zip_path} ({zip_path.stat().st_size / (1024*1024):.2f} MB)")
    print(f"  SHA-256:  {sha}")
    print(f"  Manifest: {manifest_path}")
    print("Upload both files to GitHub Releases (or your web host) and every user's app will auto-update!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
