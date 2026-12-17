(()=>{
const $=id=>document.getElementById(id), root=$('midnight-studio'); if(!root)return;
const fields=['showroom-shape','showroom-paint','mc-secondary','mc-finish','mc-plate','mc-interior','mc-wheel','mc-neon','mc-livery','mc-tyres'];
const extras=['Engine upgrade','Turbo tuning','Bulletproof tyres','Upgraded brakes','Lowered suspension','Neon underglow','Remove tracker','Repair damage'];
extras.forEach((name,i)=>{const l=document.createElement('label'), c=document.createElement('input'); c.type='checkbox';c.id='mc-extra-'+i;l.className='inline-check';l.append(c,document.createTextNode(name+' (design only)'));$('mc-extras').append(l);fields.push(c.id)});
function read(k, fallback){try{return JSON.parse(localStorage.getItem(k))??fallback}catch{return fallback}}
let fav=new Set(read('midnight-favourites',[])), presets=read('midnight-presets',[]), rows=[], filtered=[], history=[], future=[];
function store(){try{localStorage.setItem('midnight-favourites',JSON.stringify([...fav]));localStorage.setItem('midnight-presets',JSON.stringify(presets));return true}catch{$('mc-status').textContent='Browser storage unavailable';return false}}
function option(v,t){const o=document.createElement('option');o.value=v;o.textContent=t;return o}
function info(){document.dispatchEvent(new Event('vehicle-selection'));const r=rows.find(x=>x.id===$('mc-vehicle').value);$('mc-info').textContent=r?`${r.name} · ${r.category} · ${r.model||r.id} · ${r.note||'Catalogue evidence: '+(r.evidence||'unknown')}`:'No matching vehicles';$('mc-favourite').disabled=!r;$('mc-favourite').textContent=r&&fav.has(r.id)?'Remove favourite':'Favourite';$('mc-random').disabled=!filtered.length;$('mc-save').disabled=!r;}
let manifest={matches:{},bodies:{},variants:{}},library={matches:{}};
function availability(r){return library.matches[r.id]?'local':manifest.matches[r.id]?'stock':manifest.bodies?.[r.id]?'body':'missing'}
function coverage(){const counts={local:0,stock:0,body:0,missing:0};rows.forEach(r=>counts[availability(r)]++);$('mc-coverage').textContent=`${counts.local} installed · ${counts.stock} stock references · ${counts.body} body-only references · ${counts.missing} unmatched`;}
$('mc-report').onclick=()=>{const a=document.createElement('a');const url=URL.createObjectURL(new Blob([JSON.stringify(rows.map(r=>({id:r.id,name:r.name,availability:availability(r)})),null,2)],{type:'application/json'}));a.href=url;a.download='midnight-coverage.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)};
$('mc-availability').onchange=()=>filter();
function filter(preferred=$('mc-vehicle').value){const q=$('mc-search').value.toLowerCase(),cat=$('mc-category').value;filtered=rows.filter(r=>(!$('mc-availability').value||availability(r)===$('mc-availability').value)&&(!cat||r.category===cat)&&(!$('mc-favs').checked||fav.has(r.id))&&[r.name,r.model,r.id].join(' ').toLowerCase().includes(q));$('mc-vehicle').replaceChildren(...filtered.map(r=>option(r.id,r.name+' · '+(r.model||r.id))));if(filtered.some(r=>r.id===preferred))$('mc-vehicle').value=preferred;info()}
function snapshot(){return {vehicle:$('mc-vehicle').value,fields:Object.fromEntries(fields.map(id=>[id,$(id).type==='checkbox'?$(id).checked:$(id).value]))}}
function restore(s){$('mc-search').value='';$('mc-availability').value='';$('mc-category').value='';$('mc-favs').checked=false;filter(s.vehicle);for(const id of fields){if(!(id in s.fields))continue;const el=$(id);if(el.type==='checkbox')el.checked=!!s.fields[id];else el.value=s.fields[id];el.dispatchEvent(new Event('input'));}info()}
function record(){const s=snapshot();if(JSON.stringify(s)!==JSON.stringify(history.at(-1))){history.push(s);if(history.length>100)history.shift();future=[]}}
function refresh(){ $('mc-presets').replaceChildren(...presets.map((p,i)=>option(String(i),p.name)));for(const id of ['mc-load','mc-copy','mc-remove'])$(id).disabled=!presets.length; }
for(const id of fields)$(id).addEventListener('change',record);
for(const id of ['mc-search','mc-category','mc-favs'])$(id).addEventListener('input',()=>{filter();record()});$('mc-vehicle').onchange=()=>{info();record()};
$('mc-favourite').onclick=()=>{const id=$('mc-vehicle').value;if(!id)return;fav.has(id)?fav.delete(id):fav.add(id);store();filter();record()};$('mc-random').onclick=()=>{if(filtered.length){$('mc-vehicle').value=filtered[Math.floor(Math.random()*filtered.length)].id;info();record()}};
$('mc-full').onclick=async()=>{try{await $('showroom-canvas').requestFullscreen()}catch{$('mc-status').textContent='Fullscreen unavailable'}};
$('mc-save').onclick=()=>{const r=rows.find(r=>r.id===$('mc-vehicle').value);if(!r)return;presets.push({name:r.name+' / '+($('mc-plate').value||'Design'),...snapshot()});if(store())$('mc-status').textContent='Design saved locally; game save unchanged';refresh();$('mc-presets').value=String(presets.length-1)};
$('mc-load').onclick=()=>{const p=presets[Number($('mc-presets').value)];if(p){restore(p);record()}};$('mc-copy').onclick=()=>{const p=presets[Number($('mc-presets').value)];if(p){presets.push({...p,name:p.name+' (copy)'});store();refresh()}};$('mc-remove').onclick=()=>{if(presets.length&&confirm('Remove this local design preset?')){presets.splice(Number($('mc-presets').value),1);store();refresh()}};
$('mc-undo').onclick=()=>{if(history.length>1){future.push(history.pop());restore(history.at(-1))}};$('mc-redo').onclick=()=>{if(future.length){const s=future.pop();history.push(s);restore(s)}};
refresh();Promise.all([fetch('/manifest-vehicles.json').then(r=>r.json()).catch(()=>manifest),fetch('/model-library.json',{cache:'no-store'}).then(r=>r.json()).catch(()=>library)]).then(([m,l])=>{manifest=m;library=l;return fetch('/vehicle-catalogue.json')}).then(r=>{if(!r.ok)throw Error('Catalogue unavailable');return r.json()}).then(data=>{rows=data;coverage();for(const c of [...new Set(rows.map(r=>r.category))].sort())$('mc-category').append(option(c,c));filter(rows.some(r=>r.id==='7b8ab45f')?'7b8ab45f':undefined);record();}).catch(e=>$('mc-info').textContent=e.message);
document.addEventListener('vehicle-library-updated',async()=>{
 try{
  const res=await fetch('/model-library.json',{cache:'no-store'})
  if(!res.ok)return
  library=await res.json();coverage();filter()
 }catch{}
})
})();
