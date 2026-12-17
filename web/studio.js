import * as core from './studio-core.js'
const el=id=>document.getElementById(id),esc=escapeHtml
const btn=(id,label)=>`<button class="btn btn-secondary" type="button" id="${id}">${label}</button>`
const options=values=>values.map(v=>`<option value="${esc(v)}">${esc(v)}</option>`).join('')
async function get(path){
 const r=await fetch(path,{cache:'no-store'})
 if(!r.ok)throw Error('Could not read '+path)
 return r.json()
}
function read(key,fallback){
 try{return JSON.parse(localStorage.getItem('vice3-'+key)??'null')??fallback}
 catch{return fallback}
}
function save(key,value){
 try{localStorage.setItem('vice3-'+key,JSON.stringify(value));return true}
 catch{showToast('Browser storage is full or unavailable. Change was not saved.',true);return false}
}
function start(id,run){Promise.resolve().then(run).catch(e=>{el(id).textContent='Could not open this panel. '+e.message})}
function modelPanel(root,group){
 root.innerHTML=`<div class="stage"><img alt=""><canvas hidden></canvas></div>
 <p role="status"></p><div class="tools"><select aria-label="Installed 3D models"><option value="">Installed models</option></select>
 <button class="btn btn-secondary">Open GLB</button><input type="file" accept=".glb" hidden>
 <button class="btn btn-secondary" disabled>Reset view</button><button class="btn btn-secondary">Artwork</button></div>`
 const img=root.querySelector('img'),canvas=root.querySelector('canvas'),label=root.querySelector('p'),pick=root.querySelector('select'),file=root.querySelector('input')
 const [open,reset,back]=root.querySelectorAll('button')
 let instance,version=0,assets=[]
 get('/model-library.json').then(lib=>{
  assets=core.modelList(lib.assets,group)
  pick.options[0].textContent=assets.length?assets.length+' installed models':'No models installed'
  pick.disabled=!assets.length
  assets.forEach((a,i)=>pick.add(new Option(a.name,i)))
 }).catch(()=>{pick.options[0].textContent='Index unavailable';pick.disabled=true})
 function clear(){
  version++;instance?.dispose();instance=null;reset.disabled=true
  canvas.hidden=true;img.hidden=false;label.textContent='Artwork · '+img.alt
 }
 function artwork(src,title){pick.value='';img.src=src;img.alt=title;clear()}
 async function load(name,source){
  clear();const id=version;label.textContent='Opening '+name+'…'
  try{
   const blob=await source()
   if(blob.size>150*1024**2)throw Error('Choose a file under 150 MB')
   const data=await blob.arrayBuffer();core.readGlb(data)
   const viewer=await import('./studio-viewer.js')
   if(version!==id)return
   const object=await viewer.decode(data)
   if(version!==id){viewer.release(object);return}
   img.hidden=true;canvas.hidden=false
   try{instance=viewer.preview(canvas,object)}catch(e){viewer.release(object);throw Error('3D preview unavailable. Check WebGL 2 in Diagnostics.')}
   reset.disabled=false;label.textContent='3D · '+name+' · Drag to rotate, scroll to zoom'
  }catch(e){if(version===id){clear();pick.value='';label.textContent='Showing artwork. '+e.message}}
 }
 pick.onchange=()=>{const a=assets[pick.value];if(!a)return clear()
  load(a.name,async()=>{const r=await fetch(a.url);if(!r.ok)throw Error('Model file missing');return r.blob()})}
 open.onclick=()=>file.click();file.onchange=()=>{const f=file.files[0];file.value='';if(f){pick.value='';load(f.name,()=>f)}}
 reset.onclick=()=>instance?.reset();back.onclick=()=>{pick.value='';clear()}
 return artwork
}
start('locker',async()=>{
 const rows=await get('/inventory.json')
 let chosen=rows[0],stars=read('stars',[]),only=false
 el('locker').innerHTML=`<div class="tools"><input type="search" id="iq" placeholder="Search the game catalogue" aria-label="Search inventory"><select id="itype" aria-label="Category"><option value="">All categories</option>${options([...new Set(rows.map(x=>x.type))].sort())}</select>${btn('istar','★ Favourites')}<small id="itotal"></small></div>
 <div class="duo"><div class="slist" id="ilist"></div><div class="sheet"><div class="tools"><h3 id="iname"></h3>${btn('ipin','☆ Favourite')}</div><div id="ipreview"></div><details id="irefs"><summary id="irefcount"></summary><div class="tools"><input id="irefq" type="search" aria-label="Filter related game entries" placeholder="Filter by game ID or finish"><select id="ikind" aria-label="Entry type"><option value="">All types</option><option>kit</option><option>camo</option><option>finish</option><option>attachment</option></select></div><div class="slist" id="ireflist"></div></details><small>Catalogue only. Open a local model for a separate 3D preview. Save quantities are below.</small></div></div>`
 const art=modelPanel(el('ipreview'),'weapons')
 function references(){
  const entries=core.filterItems(chosen.related,el('irefq').value,el('ikind').value,null)
  el('irefcount').textContent=chosen.related.length+' related game entries'
  el('ireflist').innerHTML=entries.map(r=>`<div class="metric"><span>${esc(r.name||r.type)}</span><code>${esc(r.id)}</code></div>`).join('')||'No related game entries in this selection.'
 }
 el('irefq').oninput=el('ikind').onchange=references
 let lastSelection
 function render(){
  const items=core.filterItems(rows,el('iq').value,el('itype').value,only?stars:null)
  if(!items.includes(chosen))chosen=items[0]
  el('itotal').textContent=items.length+' / '+rows.length
  el('istar').setAttribute('aria-pressed',only)
  el('ilist').innerHTML=items.map(x=>`<button data-key="${esc(x.id)}" aria-pressed="${chosen===x}"><img alt="" width="72" src="/art/weapons/${esc(x.icon)}"><span>${esc(x.name)}<small>${esc(x.type)} · ${x.variant?'Variant':'Standard'}</small></span>${stars.includes(x.id)?'★':''}</button>`).join('')||'No matches. Try a different filter.'
  el('ipreview').parentElement.hidden=!chosen
  if(!chosen){lastSelection=null;return}
  el('irefq').value=el('ikind').value='';references()
  el('iname').textContent=chosen.name
  el('ipin').textContent=stars.includes(chosen.id)?'★ Remove':'☆ Favourite'
  if(lastSelection!==chosen)art('/art/weapons/'+chosen.icon,chosen.name)
  lastSelection=chosen
 }
 el('ilist').onclick=e=>{const id=e.target.closest('button')?.dataset.key;if(id){chosen=rows.find(x=>x.id===id);render()}}
 el('iq').oninput=el('itype').onchange=render
 el('istar').onclick=()=>{only=!only;render()}
 el('ipin').onclick=()=>{const next=core.toggle(stars,chosen.id);if(save('stars',next)){stars=next;render()}}
 render()
})
let who='lucia'
const display=x=>x[0].toUpperCase()+x.slice(1)
start('cast',()=>{
 el('cast').innerHTML=`<div class="duo"><article class="sheet"><small>STORY MODE / PROFILE</small>
 <div class="tools">${btn('lucia-pick','Lucia')}${btn('jason-pick','Jason')}</div><h3 id="cname"></h3>
 <div id="cstats"></div><div class="tools">${btn('cworld','Health & armour')}${btn('creset','Discard skill edits')}</div></article>
 <div id="portrait" class="sheet"></div></div>`
 const art=modelPanel(el('portrait'),'characters')
 function update(){
  const rows=core.profile(state.summary,who)
  el('cname').textContent=display(who)
  el('cstats').innerHTML=rows.map(([k,v])=>`<div class="metric"><span>${display(k.replace(/([A-Z])/g,' $1'))}</span><strong>${esc(v)}</strong></div>`).join('')||'<p>Load a compatible save to see this profile’s skills.</p>'
  for(const x of ['lucia','jason'])el(x+'-pick').setAttribute('aria-pressed',x===who)
  for(const card of $$('#skills-content .card')){const f=card.querySelector('.skill-inp');card.hidden=!!f&&f.dataset.who!==who}
  el('btn-save-skills').textContent='Save '+display(who)+' skills'
  el('btn-save-skills').disabled=el('creset').disabled=!rows.length
  el('btn-max-skills').disabled=!state.summary?.skills?.available
 }
 function choose(name){
  if(name!==who&&$$('.skill-inp').some(n=>n.value!==n.defaultValue)){
   if(!confirm('Discard unsaved skill changes and switch characters?'))return
   renderSkills()
  }
  who=name;update();art('/art/'+who+'-portrait-1200.webp',display(who))
 }
 el('lucia-pick').onclick=()=>choose('lucia')
 el('jason-pick').onclick=()=>choose('jason')
 el('cworld').onclick=()=>{switchTab('world');switchWorldSubtab('health')}
 el('creset').onclick=()=>{renderSkills();update()}
 document.addEventListener('slot-render',update)
 choose(who)
})
function download(name,obj){
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([JSON.stringify(obj,null,2)],{type:'application/json'}))
 a.download=name+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),15000)
}
function importer(id,fn){
 el(id).onchange=async e=>{
  const file=e.target.files[0];e.target.value=''
  if(!file)return
  try{if(file.size>512000)throw Error('Choose a smaller JSON file.');fn(JSON.parse(await file.text()))}
  catch(err){showToast('Import failed. '+err.message,true)}
 }
}
start('wardrobe',async()=>{
 const rows=await get('/clothes.json'),byId=new Map(rows.map(r=>[r.id,r]))
 let person=who,looks=read('looks',[]),favs=read('clothstars',[]),only=false,limit=60
 const drafts={lucia:{items:[],name:''},jason:{items:[],name:''}}
 const draft=()=>drafts[person]
 el('wardrobe').innerHTML=`<p>Plan looks on this device. Choosing another piece in the same slot replaces it. Outfits stay separate from your game save.</p>
 <div class="tools"><select id="owho" aria-label="Character"><option value="lucia">Lucia</option><option value="jason">Jason</option></select>
 <input type="search" aria-label="Find clothing" placeholder="Search clothing or ID" id="oq"><select id="ocat" aria-label="Clothing category"><option value="">All categories</option>${options([...new Set(rows.map(x=>x.type))].sort())}</select>
 ${btn('ofav','★ Favourites')}</div>
 <div class="duo"><div><div id="opieces" class="slist"></div><div class="tools"><small id="ocount"></small>${btn('omore','Show more')}</div></div>
 <article class="sheet"><small>FITTING ROOM</small><div class="tools"><input id="oname" maxlength="48" placeholder="Name your outfit" aria-label="Outfit name">${btn('onew','Clear draft')}</div>
 <div id="outfit"></div><div class="tools">${btn('osave','Save outfit')}${btn('oexport','Export')}${btn('oimport','Import')}<input id="ofile" type="file" accept=".json" hidden></div>
 <h3>Saved looks</h3><div id="olooks"></div></article></div>`
 function show(){
  el('owho').value=person;el('ofav').setAttribute('aria-pressed',only)
  const found=core.filterItems(rows,el('oq').value,el('ocat').value,only?favs:null).filter(r=>r.who===person)
  el('opieces').innerHTML=found.slice(0,limit).map(r=>`<div class="piece"><button data-piece="${r.id}" aria-pressed="${draft().items.includes(r)}"><span>${esc(r.name)}<small>${r.type} · ${r.id}</small></span></button><button aria-label="Favourite ${esc(r.name)}" data-star="${r.id}" aria-pressed="${favs.includes(r.id)}">${favs.includes(r.id)?'★':'☆'}</button></div>`).join('')||'No matching clothing.'
  el('ocount').textContent=found.length+' pieces';el('omore').hidden=found.length<=limit
  el('oname').value=draft().name
  el('outfit').innerHTML=draft().items.map(r=>`<div class="metric"><span><small>${r.type}</small>${esc(r.name)}</span><button class="btn btn-ghost" data-piece="${r.id}">Remove</button></div>`).join('')||'<p>Choose your first piece from the catalogue.</p>'
  el('olooks').innerHTML=looks.map((x,i)=>x.who===person?`<div class="metric"><button class="btn btn-secondary" data-load="${i}">${esc(x.name)} · ${x.ids.length}</button><button class="btn btn-ghost" data-delete="${i}">Delete</button></div>`:'').join('')||'<p>No outfits saved for '+display(person)+'.</p>'
 }
 function filter(){limit=60;el('opieces').scrollTop=0;show()}
 function load(x){
  if(drafts[x.who].items.length&&!confirm('Replace the current draft for '+display(x.who)+'?'))return
  person=x.who;drafts[person]={items:x.ids.map(id=>byId.get(id)),name:x.name};filter()
 }
 el('owho').onchange=e=>{person=e.target.value;filter()}
 el('oname').oninput=e=>draft().name=e.target.value
 el('oq').oninput=el('ocat').onchange=filter
 el('ofav').onclick=()=>{only=!only;filter()}
 el('omore').onclick=()=>{limit+=60;show()}
 el('onew').onclick=()=>{drafts[person]={items:[],name:''};show()}
 el('wardrobe').addEventListener('click',e=>{
  const d=e.target.closest('button')?.dataset;if(!d)return
  if(d.piece){draft().items=core.styleItem(draft().items,byId.get(d.piece));show()}
  if(d.star){const a=core.toggle(favs,d.star);if(save('clothstars',a)){favs=a;show()}}
  if(d.load!=null)load(looks[d.load])
  if(d.delete!=null&&confirm('Delete this saved look?')){
   const a=looks.filter((x,i)=>i!==+d.delete);if(save('looks',a)){looks=a;show()}
  }
 })
 function commit(exportOnly){
  try{
   const x=core.outfit(rows,{format:'vice-look-1',who:person,name:draft().name,ids:draft().items.map(r=>r.id)})
   if(exportOnly)return download('vice-'+person+'-outfit',x)
   const a=looks.filter(r=>r.who!==person||r.name.toLowerCase()!==x.name.toLowerCase())
   if(a.length!==looks.length&&!confirm('Update this saved look?'))return
   a.unshift(x);if(save('looks',a)){looks=a;show();showToast('Outfit saved locally.')}
  }catch(e){showToast(e.message,true)}
 }
 el('osave').onclick=()=>commit(false);el('oexport').onclick=()=>commit(true)
 el('oimport').onclick=()=>el('ofile').click();importer('ofile',raw=>load(core.outfit(rows,raw)))
 show()
})
start('tracker',async()=>{
 const {rows,bounds}=await get('/places.json'),types=[...new Set(rows.map(r=>r.type))]
 let key,found,selected,zoom=1,visible=[]
 el('tracker').innerHTML=`<div class="tools"><select id="tscope" aria-label="Checklist"></select><input type="search" id="tq" placeholder="Search name or hint" aria-label="Search locations"><select id="tcat" aria-label="Collection"><option value="">All collections</option>${options(types)}</select><select id="tmode" aria-label="Progress filter"><option>All</option><option>Remaining</option><option>Found</option></select></div>
 <div class="metric"><b id="tstats"></b><progress max="100" id="tbar" aria-label="Collection progress"></progress></div>
 <div class="duo"><div id="tlist" class="slist"></div><article class="sheet"><div class="terrain"><img alt="Leonida terrain" src="/art/land.webp"></div><div class="tools">${btn('tzoom','Zoom in')}${btn('tnext','Next location')}</div><h3 id="tname"></h3><p id="thint"></p><small id="tpoint"></small><div class="tools">${btn('ttoggle','Mark found')}</div></article></div>
 <div class="tools">${btn('texport','Export progress')}${btn('timport','Import progress')}<input type="file" hidden accept=".json" id="tfile"><small id="tmatch"></small></div>
 <small>Manual checklist in this browser. Progress follows the slot name, including when a slot is reused. Locations from <a href="https://jeanropke.github.io/GTAVIMap/">GTAVIMap by jeanropke</a> via Save Garage. Counts refer to map entries.</small>`
 function show(){
  const cat=el('tcat').value,mode=el('tmode').value,q=el('tq').value.toLowerCase().trim(),set=new Set(found)
  const group=rows.filter(x=>!cat||cat===x.type),p=core.progress(group,found)
  visible=group.filter(r=>(r.name+' '+r.note+' '+r.type).toLowerCase().includes(q)&&(mode==='All'||set.has(r.id)===(mode==='Found')))
  if(!visible.includes(selected))selected=visible[0]
  el('tstats').textContent=p.count+' / '+p.total+' found · '+p.percent+'%'
  el('tbar').value=p.percent;el('tmatch').textContent=visible.length+' shown'
  el('tlist').innerHTML=visible.map((r,i)=>`<button data-point="${i}" aria-pressed="${r===selected}"><span>${set.has(r.id)?'✓':'○'}</span><span>${esc(r.name)}<small>${esc(r.type)}</small></span></button>`).join('')||'No matching locations.'
  el('tname').textContent=selected?.name||'No locations to show'
  el('thint').textContent=selected?.note||''
  el('tpoint').textContent=selected?'X, Y, Z  ·  '+selected.xyz.join(' / '):''
  for(const id of ['ttoggle','tnext','tzoom'])el(id).hidden=!selected
  const map=el('tracker').querySelector('.terrain');map.hidden=!selected
  if(!selected)return
  el('ttoggle').textContent=set.has(selected.id)?'Mark remaining':'Mark found'
  el('tnext').disabled=visible.length<2
  const [x,y]=core.locationXY(selected.xyz,bounds)
  const image=map.querySelector('img');image.style.width=zoom*155+'%';image.style.transform='translate('+(-100*x)+'%,'+(-100*y)+'%)'
  el('tzoom').textContent=zoom===1?'Zoom in':'Zoom out'
 }
 function load(){key='tracker-'+el('tscope').value;found=core.checkList(rows,{format:'vice-tracker-1',found:read(key,[])});show()}
 function scope(){
  const slot=state.activeSlot
  if(el('tscope').dataset.slot===(slot||'none'))return
  el('tscope').dataset.slot=slot||'none'
  el('tscope').innerHTML=(slot?'<option value="'+esc(slot)+'">Active slot</option>':'')+'<option value="personal">Personal checklist</option>';load()
 }
 function commit(ids){if(save(key,ids)){found=ids;show()}}
 function focus(){el('tlist').querySelector('[aria-pressed=true]')?.scrollIntoView({block:'nearest'})}
 el('tscope').onchange=load
 el('tcat').onchange=el('tmode').onchange=el('tq').oninput=()=>{selected=null;el('tlist').scrollTop=0;show()}
 el('tlist').onclick=e=>{const b=e.target.closest('button');if(b){selected=visible[+b.dataset.point];show();focus()}}
 el('tzoom').onclick=()=>{zoom=zoom===1?4:1;show()}
 el('tnext').onclick=()=>{selected=visible[(visible.indexOf(selected)+1)%visible.length];show();focus()}
 el('ttoggle').onclick=()=>{commit(core.toggle(found,selected.id));focus()}
 el('texport').onclick=()=>download('vice-progress',{format:'vice-tracker-1',found})
 el('timport').onclick=()=>el('tfile').click()
 importer('tfile',raw=>{const ids=core.checkList(rows,raw);if(confirm('Replace this checklist with '+ids.length+' found locations?'))commit(ids)})
 document.addEventListener('slot-render',scope);scope()
})
const events=[]
let xbox='No connection request yet'
function logEvent(message){
 events.unshift({at:new Date().toISOString(),message});events.length=Math.min(events.length,25)
 el('session-log').innerHTML=events.map(e=>`<div class="metric"><small>${esc(e.at)}</small>${esc(e.message)}</div>`).join('')
}
window.addEventListener('error',()=>logEvent('Interface error'))
window.addEventListener('unhandledrejection',()=>logEvent('Background task failed'))
const previousApi=api
api=async function(path,opts){
 const isCloud=path==='/api/cloud/list'
 if(isCloud)xbox='Connecting…'
 try{
  const r=await previousApi(path,opts)
  if(isCloud){xbox='List received · '+r.slots.length+' saves';logEvent('Xbox list received')}
  if(path==='/api/cloud/logout'){xbox='Disconnected';logEvent(xbox)}
  return r
 }catch(err){
  if(isCloud)xbox='Connection failed'
  logEvent((path.startsWith('/api/cloud/')?'Xbox':path.includes('/keys/')?'Key':path.includes('/updater/')?'Update':'Editor')+' request failed')
  throw err
 }
}
el('run-checks').onclick=async()=>{
 const run=el('run-checks'),out=el('check-results'),button=el('save-checks')
 run.disabled=button.disabled=true;out.textContent='Checking workspace, backups and models…'
 const checks=[],add=(name,status,detail)=>checks.push({name,status,detail})
 try{
  const info=await api('/api/status')
  add('Editor service','Pass','Version '+info.version)
  add('Save keys',info.keysLoaded?'Pass':'Info',info.keysLoaded?'Loaded':'Unavailable')
 }catch{add('Editor service','Review','Restart the local launcher')}
 try{
  const result=await api('/api/diagnostics')
  add('Local saves · SHA-256 and parsing',...core.statusOf(result.slots))
  add('Installed GLBs · header and mesh metadata',...core.statusOf(result.models))
  if(result.xbox){
   add('Xbox app folder',result.xbox.xboxAppInstalled?'Pass':'Review',result.xbox.xboxAppInstalled?'Detected':'Not detected')
   add('Gaming Services',result.xbox.gamingServicesRunning?'Pass':'Review',result.xbox.gamingServicesRunning?'Running':'Could not verify')
  }else add('Xbox environment',result.windows?'Review':'Info',result.windows?'Check unavailable':'Requires Windows')
 }catch{add('Workspace','Review','Local checks failed')}
 add('Xbox list · last request',xbox==='Connection failed'?'Review':'Info',xbox)
 try{
  const r=await api('/api/backups/verify')
  add('Backup SHA-256',...core.statusOf({total:r.results.length,failed:r.results.filter(x=>!x.ok).length}))
 }catch{add('Backups','Review','Cannot read backup index')}
 try{
  const key='vice-probe-'+Date.now();localStorage.setItem(key,'1')
  const ok=localStorage.getItem(key)==='1';localStorage.removeItem(key)
  if(!ok)throw Error()
  add('Browser storage','Pass','Write and read passed')
 }catch{add('Browser storage','Review','Check site storage permissions')}
 try{
  const gl=document.createElement('canvas').getContext('webgl2')
  if(!gl)throw Error()
  gl.getExtension('WEBGL_lose_context')?.loseContext()
  add('WebGL 2','Pass','Context created')
 }catch{add('WebGL 2','Review','Try hardware acceleration in your browser')}
 logEvent('Checks finished')
 const report={created:new Date().toISOString(),checks,events:[...events]}
 out.innerHTML=checks.map(c=>`<div class="metric"><span>${esc(c.name)}<small>${esc(c.detail)}</small></span><strong class="${c.status}">${c.status}</strong></div>`).join('')
 button.onclick=()=>download('vice-diagnostics',report);button.disabled=run.disabled=false
}
logEvent('Studio loaded')
const search=el('nav-search'),menu=el('nav-toggle')
function openMenu(on){
 el('side-tools').classList.toggle('opened',on);menu.setAttribute('aria-expanded',on)
 menu.textContent=on?'Close tools':'Browse tools'
}
menu.onclick=()=>openMenu(menu.getAttribute('aria-expanded')!=='true')
search.oninput=()=>{
 const query=search.value.trim().toLowerCase()
 for(const b of $$('.nav-item'))b.hidden=!b.textContent.toLowerCase().includes(query)
 for(const h of $$('.nav-list .sidebar-title'))h.hidden=!!query
 el('no-tools').hidden=!!document.querySelector('.nav-item:not([hidden])')
}
search.onkeydown=e=>{
 if(e.key==='Escape'){search.value='';search.oninput()}
 if(e.key==='Enter')document.querySelector('.nav-item:not([hidden])')?.click()
}
const previousSwitch=switchTab
switchTab=function(tab){
 previousSwitch(tab)
 if(!el('tab-'+tab)?.classList.contains('active'))return
 search.value='';search.oninput();openMenu(false)
 for(const b of $$('.nav-item'))b.setAttribute('aria-current',b.dataset.tab===tab?'page':'false')
 document.querySelector('.main').scrollTop=0
 window.scrollTo(0,0)
}
