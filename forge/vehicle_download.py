"""Download one vehicle from the shipped model manifest. Never accept a caller URL."""
import json
import re
import struct
from http.client import HTTPException
from urllib import request, error

class SourceError(Exception):
    pass

class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def select(index, vehicle, config):
    if not isinstance(vehicle, str) or not re.fullmatch('[a-f0-9]{8}', vehicle):
        raise ValueError('Select a vehicle first.')
    if not isinstance(config, str) or not re.fullmatch('[0-9]{0,6}', config):
        raise ValueError('Invalid configuration.')
    stock = index['matches'].get(vehicle)
    if config:
        variants = index['variants'].get(stock['name'], []) if stock else []
        item = next((v for v in variants if str(v['config']) == config), None)
    else:
        item = stock or index['bodies'].get(vehicle)
    if not item:
        raise LookupError('Missing link for this vehicle or configuration.')
    name = item['name']
    if not re.fullmatch(r'[A-Za-z0-9_-]+', name):
        raise ValueError('Invalid model name.')
    if item.get('kind') == 'body':
        path = f'vehicle_body/{name}.glb'
        suffix = 'body'
    else:
        suffix = str(item['config'])
        if not re.fullmatch('[0-9]{1,6}', suffix):
            raise ValueError('Invalid model configuration.')
        path = f'vehicle_config/{name}/{suffix}.glb'
    if item['url'] != 'https://leonidapedia.wiki/media/models/' + path:
        raise ValueError('Unexpected model address.')
    if type(item['bytes']) is not int or not 20 < item['bytes'] <= 150*1024*1024:
        raise ValueError('Invalid size in model index.')
    return item, f'{name}-{suffix}.glb'

def retrieve(item):
    req = request.Request(
        item['url'],
        headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
            'Accept': '*/*',
            'Referer': 'https://leonidapedia.wiki/',
        },
    )
    try:
        with request.build_opener(NoRedirect()).open(req, timeout=40) as response:
            data = response.read(item['bytes']+1)
    except error.HTTPError as exc:
        raise SourceError(f'Model host returned HTTP {exc.code}.') from exc
    except (OSError, HTTPException) as exc:
        raise SourceError('Could not reach the model host.') from exc
    if len(data) != item['bytes']:
        raise SourceError('File size differs from the catalogue.')
    magic, version, total, size, kind = struct.unpack_from('<4sIII4s', data)
    if (magic,version,total,kind) != (b'glTF',2,len(data),b'JSON') or not 0 < size <= total-20:
        raise SourceError('Invalid GLB file.')
    try:
        doc = json.loads(data[20:20+size])
        if doc['asset']['version'] != '2.0' or not doc['meshes']:
            raise ValueError
        for ref in doc.get('buffers', []) + doc.get('images', []):
            if ref.get('uri') and not ref['uri'].startswith('data:'):
                raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise SourceError('The file is not a self-contained vehicle model.') from exc
    return data

# Keep batch downloads separate from user imports and their generated index.
from functools import lru_cache
from threading import Lock
import shutil
from .backups import atomic_write_bytes

_install_lock=Lock()

@lru_cache(maxsize=3)
def _index(path, mtime):
    return json.loads(path.read_text(encoding='utf-8'))

def catalog(web):
    path = web / 'manifest-vehicles.json'
    return _index(path, path.stat().st_mtime_ns)

def stored(web, vehicle, item):
    suffix = 'body' if item.get('kind') == 'body' else str(item['config'])
    folder = web / 'model-library' / 'car-cache'
    if not folder.resolve().is_relative_to(web.resolve()):
        raise ValueError('Unexpected download directory.')
    return folder / f'{vehicle}-{suffix}.glb'

def installed(path, item):
    try:
        if path.is_symlink() or path.stat().st_size != item['bytes']:
            return False
        with path.open('rb') as src:
            return src.read(12) == struct.pack('<4sII',b'glTF',2,item['bytes'])
    except OSError:
        return False

def install(web, vehicle, item):
    path = stored(web,vehicle,item)
    with _install_lock:
        if installed(path,item):
            return False
        if shutil.disk_usage(web).free < item['bytes'] + 50*1024*1024:
            raise SourceError('Not enough disk space.')
        data = retrieve(item)
        path.parent.mkdir(parents=True,exist_ok=True)
        atomic_write_bytes(path,data)
        return True

def library_index(web):
    base = json.loads((web / 'model-library.json').read_text(encoding='utf-8'))
    directory = web / 'model-library' / 'car-cache'
    if not directory.is_dir():
        return base
    index = catalog(web)
    base['configs'] = {}
    for path in directory.glob('*.glb'):
        match = re.fullmatch(r'([a-f0-9]{8})-(body|[0-9]{1,6})', path.stem)
        if not match:
            continue
        vehicle, suffix = match.groups()
        try:
            item, filename = select(index, vehicle, '' if suffix=='body' else suffix)
        except (LookupError,ValueError):
            continue
        if path != stored(web,vehicle,item) or not installed(path,item):
            continue
        asset = dict(name=filename[:-4], group='car-cache', url='/model-library/car-cache/'+path.name,
                     body=suffix=='body')
        base['assets'].append(asset)
        base['configs'][vehicle+':'+suffix]=asset
        if suffix in ('0','body'):
            base['matches'].setdefault(vehicle,asset)
    return base
