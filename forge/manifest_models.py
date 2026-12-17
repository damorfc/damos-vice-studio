import json, zipfile, argparse
from pathlib import Path
from urllib.parse import urlsplit
from .model_library import ROOT, norm

def joaat(s):
    h=0
    for b in s.lower().encode():
        h=(h+b)&0xffffffff; h=(h+(h<<10))&0xffffffff; h^=h>>6
    h=(h+(h<<3))&0xffffffff; h^=h>>11; h=(h+(h<<15))&0xffffffff
    return f'{h:08x}'

def build(path,root=ROOT):
    stock={}; variants={}; count=0
    with zipfile.ZipFile(path) as z, z.open('models.jsonl') as f:
        for line in f:
            r=json.loads(line); count+=1
            if r['model_kind']!='vehicle_config' or r['validator']['errors']: continue
            u=urlsplit(r['glb'])
            if u.scheme!='https' or u.hostname!='leonidapedia.wiki' or not u.path.startswith('/media/models/vehicle_config/'): continue
            name=r['asset']; config=r['source'].get('config')
            if not isinstance(config,int): continue
            item={'name':name,'config':config,'url':r['glb'],'bytes':r['bytes']}
            variants.setdefault(name,{})[config]=item
            if config==0: stock[name]=item
    hashes={joaat(n):n for n in stock}; rows=json.loads((root/'vehicle-catalogue.json').read_text()); matches={}; missing=[]
    for r in rows:
        name=r.get('model','') or hashes.get(r['id'])
        if name in stock: matches[r['id']]=stock[name]
        else: missing.append(r['name'])
    result={'records':count,'matches':matches,'variants':{k:list(v.values()) for k,v in variants.items()},'unmatched':missing}
    (root/'manifest-vehicles.json').write_text(json.dumps(result),encoding='utf8'); return result
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('zip',type=Path); a=p.parse_args();r=build(a.zip);print(len(r['matches']),'matched;',len(r['unmatched']),'unmatched')
