"""Damo integration: Xbox Cloud snapshot & Save Garage safe upload via native bridge."""
from pathlib import Path
from datetime import datetime, timezone
import math
import uuid
from . import native_bridge, discovery, backup, xboxsave, workspaces, uploads
from .common import GTA6_TITLE_ID, safe_file, ToolError
from .storage import Storage
from .transport import Transport


def _connect_gta6(root):
    root = Path(root)
    scripts = Path(__file__).parent / 'windows'
    broker = native_bridge.start(data_dir=root, scripts_dir=scripts)
    try:
        games = discovery.discover(broker)
        account = dict(broker.state)
        game = next((g for g in games if g['ready'] and g['id'] == GTA6_TITLE_ID), None)
        if not game:
            raise ToolError('GTA VI was not offered for this Xbox account')
    finally:
        broker.close()
    broker = native_bridge.start(game['target'], data_dir=root, scripts_dir=scripts)
    try:
        identity = native_bridge.NativeIdentity(broker)
        if str(identity.xuid) != str(account['xuid']):
            broker.close()
            raise ToolError('Xbox account changed; reconnect')
    except Exception:
        broker.close()
        raise
    storage = Storage(Transport(broker), identity, game['target'], lock_file=root / 'locks.json')
    return broker, account, storage


def snapshot(root):
    root = Path(root)
    broker, account, storage = _connect_gta6(root)
    try:
        folder = root / 'downloads' / uuid.uuid4().hex
        inventory = backup.backup(storage, folder)
    finally:
        broker.close()
    return account.get('gamertag', ''), folder, story_slots(folder, inventory)


def upload_slot(root, slot, asav_bytes, source_folder, container_name):
    """Safely upload an edited Xbox ASAV v2 save using Save Garage's backup-first + lock + verify pipeline."""
    root = Path(root)
    h = xboxsave.parse_header(asav_bytes)
    xboxsave.check_story_header(h, len(asav_bytes))
    if h.version != xboxsave.XBOX or not h.checksum_ok:
        raise ToolError('Edited save failed Xbox ASAV v2 header validation')
    if h.slot != slot:
        raise ToolError(f'Save slot mismatch ({h.slot} != {slot})')
    hdr_bytes = xboxsave.save_game_header(asav_bytes)

    run_id = uuid.uuid4().hex
    work_dir = root / 'workspaces' / run_id
    plan_dir = root / 'uploads' / run_id
    after_dir = root / 'after' / run_id

    workspaces.copy_workspace(Path(source_folder), work_dir)
    w, _ = workspaces.load(work_dir)
    target_c = next((c for c in w['containers'] if c['name'] == container_name), None)
    if not target_c:
        raise ToolError(f'Cloud container not found in backup workspace: {container_name}')
    by_name = {f['name']: f['path'] for f in target_c['files']}
    if xboxsave.BLOB_DATA not in by_name or xboxsave.BLOB_HEADER not in by_name:
        raise ToolError('Selected cloud container is missing Save Game Data or Save Game Header')

    safe_file(work_dir, by_name[xboxsave.BLOB_DATA]).write_bytes(asav_bytes)
    safe_file(work_dir, by_name[xboxsave.BLOB_HEADER]).write_bytes(hdr_bytes)

    uploads.prepare(work_dir, [container_name], 'edited', plan_dir)
    broker, account, storage = _connect_gta6(root)
    try:
        journal = uploads.execute(storage, plan_dir, after_dir)
    finally:
        broker.close()

    after_inv = backup.verify(after_dir)
    updated_slots = story_slots(after_dir, after_inv)
    return {
        'ok': True,
        'slot': slot,
        'gamertag': account.get('gamertag', ''),
        'verified': bool(journal.get('cloud_verified')),
        'backupFolder': str(plan_dir / 'before-upload'),
        'afterFolder': str(after_dir),
        'slots': updated_slots,
    }


def story_slots(folder, inventory):
    slots = {}
    for c in inventory['containers']:
        atoms = {a['name']: a for a in c['atoms']}
        if not {xboxsave.BLOB_DATA, xboxsave.BLOB_HEADER} <= atoms.keys():
            continue
        path = safe_file(folder, atoms[xboxsave.BLOB_DATA]['path'])
        raw = path.read_bytes()
        try:
            h = xboxsave.parse_header(raw)
            xboxsave.check_story_header(h, len(raw))
            if h.version != xboxsave.XBOX or not h.checksum_ok:
                continue
            if safe_file(folder, atoms[xboxsave.BLOB_HEADER]['path']).read_bytes() != xboxsave.save_game_header(raw):
                continue
        except xboxsave.XboxSaveError:
            continue
        if h.slot in slots:
            raise ToolError('Ambiguous cloud slot: ' + h.slot)
        slots[h.slot] = {
            'slot': h.slot,
            'title': h.title,
            'percent': round(h.percent, 2) if math.isfinite(h.percent) else None,
            'path': str(path),
            'folder': str(folder),
            'container': c['container']['fileName'],
        }
    return slots
