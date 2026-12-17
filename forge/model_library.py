"""Local, opt-in model pack downloader. No game save access."""
import urllib.error
import argparse, hashlib, json, re, tempfile, urllib.request, zipfile, shutil, struct
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]/'web'
INDEX='https://www.leonidapedia.wiki/downloads/index.json'
def norm(s): return re.sub(r'[^a-z0-9]','',s.lower())
def aliases(stem):
    m=re.search(r'\(([^()]+)\)$',stem)
    return {norm(stem),norm(m.group(1)) if m else norm(stem),norm(stem[:m.start()]) if m else norm(stem)}-{''}
def valid(p):
    with p.open('rb') as f: h=f.read(12)
    return len(h)==12 and struct.unpack('<4sII',h)==(b'glTF',2,p.stat().st_size)
def ingest(z, group, root=ROOT):
    dest=root/'model-library'/group; dest.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(z) as a:
        for info in a.infolist():
            if not info.filename.lower().endswith('.glb'): continue
            if info.file_size>150*1024**2: continue
            stem=Path(info.filename.replace('\\','/')).stem
            name=hashlib.sha256(info.filename.encode()).hexdigest()[:20]+'.glb'
            target=dest/name; tmp=dest/(name+'.tmp')
            with a.open(info) as src,tmp.open('wb') as out: shutil.copyfileobj(src,out)
            if not valid(tmp): tmp.unlink(); continue
            tmp.replace(target); target.with_suffix('.json').write_text(json.dumps({'name':stem}),encoding='utf8')
def rebuild(root=ROOT):
    rows=json.loads((root/'vehicle-catalogue.json').read_text(encoding='utf8')); assets=[]
    for p in sorted((root/'model-library').glob('*/*.glb')):
        if p.parent.name == 'car-cache': continue
        meta=p.with_suffix('.json'); name=json.loads(meta.read_text(encoding='utf8'))['name'] if meta.exists() else p.stem
        assets.append({'name':name,'group':p.parent.name,'url':'/'+p.relative_to(root).as_posix()})
    matches={}
    for r in rows:
        for key in (norm(r.get('model','')),norm(r['name'])):
            if not key: continue
            found=[a for a in assets if a['group'].startswith('vehicles-') and key in aliases(a['name'])]
            if len(found)==1: matches[r['id']]=found[0]; break
            if len(found)>1: break
    result={'assets':assets,'matches':matches}; (root/'model-library.json').write_text(json.dumps(result),encoding='utf8'); return result
def download(item, path):
    from urllib.parse import urlsplit
    url=item['url']; u=urlsplit(url)
    if u.scheme!='https' or u.hostname not in ('leonidapedia.wiki','www.leonidapedia.wiki'): raise ValueError('Unexpected download host')
    h=hashlib.sha256(); n=0
    with urllib.request.urlopen(url,timeout=60) as src,path.open('wb') as out:
        while True:
            b=src.read(1024*1024)
            if not b: break
            n+=len(b)
            if n>item['bytes']: raise ValueError('Archive too large')
            h.update(b); out.write(b)
    if n!=item['bytes'] or h.hexdigest()!=item['sha256']: raise ValueError('Archive checksum mismatch')
def main():
    p=argparse.ArgumentParser(); p.add_argument('--vehicles-only',action='store_true'); p.add_argument('--import-zip',type=Path); p.add_argument('--import-folder',type=Path); p.add_argument('--group',default='vehicles-local'); a=p.parse_args()
    if a.import_folder:
        if not a.import_folder.is_dir(): p.error('Folder not found')
        groups={'cars':'vehicles-cars','bikes':'vehicles-bikes','aircraft':'vehicles-aircraft','service':'vehicles-service','standout':'vehicles-standout','not-in-the-menu':'vehicles-not-in-the-menu','special':'vehicles-standout','other':'vehicles-not-in-the-menu','watercraft':'vehicles-watercraft','weapons':'weapons','characters':'characters','animals':'animals'}
        for path in sorted(a.import_folder.glob('*.zip')):
            group=next((v for k,v in groups.items() if re.search(r'(?<![a-z])'+k+r'(?![a-z])',path.stem.lower())),None)
            if not group:
                print('Unrecognized pack, skipped:',path.name); continue
            item=next((i for i in json.loads(Path(__file__).with_name('model_packs.json').read_text()) if i['id']=='models-'+group),None)
            if item: verify(path,item)
            ingest(path,group); print('Imported',path.name)
        result=rebuild(); print(len(result['assets']),'models;',len(result['matches']),'matched vehicles'); return
    if a.import_zip:
        if not re.fullmatch(r'[a-z0-9-]+',a.group): p.error('Invalid group')
        ingest(a.import_zip,a.group); rebuild(); return
    items=json.loads(Path(__file__).with_name('model_packs.json').read_text())
    failures=[]
    cache=ROOT.parent/'model-packs'; cache.mkdir(exist_ok=True)
    for item in items:
        ident=item['id']
        if not (ident.startswith('models-vehicles-') or (not a.vehicles_only and ident in ('models-weapons','models-characters','models-animals'))): continue
        print('Downloading',item['filename'],flush=True)
        path=cache/item['filename']
        try:
            if not path.exists():
                partial=path.with_suffix('.part')
                try: download(item,partial); partial.replace(path)
                finally: partial.unlink(missing_ok=True)
            verify(path,item)
            ingest(path,ident.removeprefix('models-'))
            result=rebuild(); print(len(result['assets']),'models;',len(result['matches']),'matched vehicles',flush=True)
        except (OSError,ValueError,zipfile.BadZipFile) as e:
            failures.append(item['filename']); print('Failed:',e,flush=True)
    if failures:
        print('Missing packs:',', '.join(failures)); print('Download missing packs in your browser and use Import Downloaded Models.bat.'); raise SystemExit(1)

def verify(path,item):
    with path.open('rb') as f: digest=hashlib.file_digest(f,'sha256').hexdigest()
    if path.stat().st_size!=item['bytes'] or digest!=item['sha256']: raise ValueError('Archive checksum mismatch: '+path.name)
if __name__=='__main__':
    try: main()
    except (urllib.error.URLError, OSError, ValueError, zipfile.BadZipFile) as e:
        print('Model library operation failed:',e)
        print("If access is forbidden, download the packs in your browser from https://www.leonidapedia.wiki/downloads/3d-models and right-click the Damo's Vice Studio tray icon -> Import Downloaded Models Folder.")
        raise SystemExit(1)
