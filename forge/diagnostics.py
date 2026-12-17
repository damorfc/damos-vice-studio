"""Read-only checks. Never include local paths, profile identifiers or save data."""
import hashlib
import json
import re
import struct
from .jsav import JsavArchive

def models(web):
    from .vehicle_download import library_index
    index = library_index(web)
    assets = index['assets']
    if not isinstance(assets, list):
        raise ValueError('Invalid model index')
    failures = 0
    seen = set()
    for item in assets:
        try:
            url = item['url']
            if not re.fullmatch(r'/model-library/[\w-]+/[\w-]+\.glb', url) or url in seen:
                raise ValueError
            seen.add(url)
            path = (web / url[1:]).resolve()
            if not path.is_relative_to(web.resolve()):
                raise ValueError
            with path.open('rb') as file:
                magic, version, length, size, kind = struct.unpack('<4sIII4s', file.read(20))
                if (magic, version, length, kind) != (b'glTF', 2, path.stat().st_size, b'JSON'):
                    raise ValueError
                if not 0 < size <= min(length-20, 32*1024*1024):
                    raise ValueError
                doc = json.loads(file.read(size))
                if doc.get('asset', {}).get('version') != '2.0' or not doc.get('meshes'):
                    raise ValueError
        except (OSError, TypeError, ValueError, AttributeError, KeyError, struct.error):
            failures += 1
    return {'total':len(assets), 'failed':failures}

def inspect_workspace(state):
    with state.lock:
        store = state.backups
        slots = {p.name.removesuffix('.meta.json') for p in store.slots_dir.glob('*.meta.json')}
        slots.update(p.stem for p in store.slots_dir.glob('*.sav'))
        failures = 0
        for slot in slots:
            try:
                data, meta = store.load_active_slot(slot)
                JsavArchive.parse(data)
                if meta.get('slot') != slot or meta.get('sha256') != hashlib.sha256(data).hexdigest():
                    failures += 1
            except Exception:
                failures += 1
        return {'total':len(slots), 'failed':failures}
