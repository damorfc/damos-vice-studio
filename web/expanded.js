(() => {
  'use strict';
  const key='damo-expanded-v2';
  const defaults={notes:[],pins:[],goals:[],profiles:[],theme:'vice',privacy:false,activity:[]};
  let local={...defaults};
  try { const saved=JSON.parse(localStorage.getItem(key)||'{}'); for(const k of Object.keys(defaults)) if(typeof saved[k]===typeof defaults[k] && (Array.isArray(defaults[k])?Array.isArray(saved[k]):true)) local[k]=saved[k]; } catch(_){}
  const esc=escapeHtml;
  function persist(){try{localStorage.setItem(key,JSON.stringify(local));}catch(e){showToast('Local preferences could not be saved.',true);}}
  function record(label){local.activity.unshift({label,time:new Date().toISOString()});local.activity=local.activity.slice(0,100);persist();}
  function card(title,body){return `<div class="card"><h3>${esc(title)}</h3>${body}</div>`;}
  function jump(tab,label){return `<button class="btn btn-secondary" data-jump="${tab}">${esc(label)}</button>`;}
  function list(name,label){return `<form data-list="${name}" class="expanded-form"><label>${esc(label)}<input name="entry" maxlength="120" required></label><button class="btn btn-primary">Add</button></form><div>${local[name].map((v,i)=>`<div class="expanded-row"><span>${esc(v)}</span><button class="btn btn-secondary" data-remove="${name}" data-index="${i}">Remove</button></div>`).join('')||'<p class="muted">Nothing recorded yet.</p>'}</div>`;}
  function render(tab){const root=document.getElementById('expanded-'+tab);if(!root)return; const m=state.meta||{},s=state.summary||{};
    if(tab==='dashboard'){
      const tools=[['garage','Midnight Customs','Showroom'],['skills','Character Studio','Skills & profiles'],['outfits','Outfit Manager','Local presets'],['ammo','Ammu-Nation Studio','Game inventory'],['map','Collectibles Tracker','Leonida map'],['diagnostics','Advanced Diagnostics','System checks']];
      root.innerHTML=`<div class="expanded-hero"><span class="eyebrow">LEONIDA &nbsp; / &nbsp; STORY MODE</span>
      <h2>${esc(m.mission||m.title||'Vice City')}</h2><p>${state.activeSlot?(local.privacy?'Active save':esc(state.activeSlot))+' · '+(typeof m.percent==='number'?m.percent.toFixed(1)+'% complete':'Loaded'):'Choose a save or explore the studios offline.'}</p>
      <div class="row-actions"><button class="btn btn-primary" data-jump="connect">Xbox Cloud Saves</button><button class="btn btn-secondary" id="sample-start">Load sample save</button></div></div>
      <div class="deck">${tools.map(([id,name,detail],i)=>`<button data-jump="${id}"><span>0${i+1} / ${detail}</span><strong>${name}</strong></button>`).join('')}</div>
      <div class="row-actions mt">${jump('backups','Save recovery')}${jump('money','Money editor')}${jump('settings','Themes & help')}</div>`;
      document.getElementById('sample-start').onclick=()=>document.getElementById('btn-load-demo').click();
    }
    if(tab==='properties')root.innerHTML=card('Property notebook','<p class="muted">Local planning only. Ownership and property unlocks are not verified.</p>'+list('notes','Property / safehouse name'))+card('Garage spaces',`<p>${s.garage?.available?esc((s.garage.vehicles||[]).length+' vehicle entries in active save'):'Load a compatible save.'}</p>${jump('garage','View garage')}`);
    if(tab==='map')root.innerHTML=card('Personal map & collectible tracker','<p class="muted">Schematic planning grid, not an accurate GTA VI map. Add your own location labels; no teleport or game changes.</p><div class="planning-grid">'+local.pins.map((v,i)=>`<span style="grid-column:${i%4+1}">${esc(v)}</span>`).join('')+'</div>'+list('pins','Location or collectible'));
    if(tab==='progress')root.innerHTML=card('Story progress',`<p>${typeof m.percent==='number'?esc(m.percent.toFixed(1)+'%'):'No active save'}</p>${jump('missions','Mission editor')}${jump('stats','Save statistics')}`)+card('Personal achievement checklist','<p class="muted">Manual tracker; not Xbox achievement data.</p>'+list('goals','Achievement or goal'));
    if(tab==='profiles')root.innerHTML=card('Playthrough profiles','<p class="muted">Local labels only; do not duplicate or change game saves.</p>'+list('profiles','Profile name'))+card('Presets',jump('garage','Vehicle design presets')+jump('premium','Existing premium presets'));
    if(tab==='activity')root.innerHTML=card('Local activity','<p class="muted">Records successful editor edits in this browser and local planning changes; not an Xbox audit log.</p>'+local.activity.map(a=>`<div class="expanded-row"><span>${esc(a.label)}</span><small>${esc(a.time)}</small></div>`).join(''));
    if(tab==='lab')root.innerHTML=card('Experimental features','<p>Unavailable pending save-format verification: Scooter Bro delivery, vehicle insertion, property unlocks, weather, weapon attachments, writing outfits into saves and teleportation.</p><p>Cloud upload and deletion remain disabled.</p>'+jump('browser','Existing advanced save data viewer'));
    if(tab==='settings')root.innerHTML=card('Appearance',`<label>Theme<select id="expanded-theme">${['vice','midnight','oled'].map(t=>`<option ${local.theme===t?'selected':''}>${t}</option>`).join('')}</select></label><label><input id="expanded-privacy" type="checkbox" ${local.privacy?'checked':''}> Hide slot identifier in Command Centre (not global privacy mode)</label>`)+card('Help & updates','<p>Connect to Xbox, wait 10 seconds, then open the Xbox app. Use a sample save to test editing. Back up before changes. This build is v3.0.1; live cloud writes are disabled.</p>'+jump('connect','Connection and update controls'));
  }
  function theme(){document.documentElement.dataset.expandedTheme=local.theme;}
  theme();
  const originalSwitch=switchTab;switchTab=function(tab){originalSwitch(tab);render(tab);};
  const originalRender=renderAllEditors;renderAllEditors=function(){originalRender();render('dashboard');};
  const originalApi=api;api=async function(path,opts){const result=await originalApi(path,opts);if(/\/edit$/.test(path)&&result.changed)record('Saved local edits ('+(result.changes||[]).length+' changes)');return result;};
  document.addEventListener('click',e=>{const b=e.target.closest('[data-jump],[data-remove]');if(!b)return;if(b.dataset.jump){switchTab(b.dataset.jump);return;}const k=b.dataset.remove;if(!['notes','pins','goals','profiles'].includes(k))return;local[k].splice(Number(b.dataset.index),1);record('Removed local '+k+' entry');render(document.querySelector('.tab-panel.active').id.slice(4));});
  document.addEventListener('submit',e=>{const k=e.target.dataset.list;if(!['notes','pins','goals','profiles'].includes(k))return;e.preventDefault();const v=new FormData(e.target).get('entry').trim();if(!v||local[k].length>=100)return;local[k].push(v);record('Added local '+k+' entry');render(document.querySelector('.tab-panel.active').id.slice(4));});
  document.addEventListener('change',e=>{if(e.target.id==='expanded-theme'){local.theme=e.target.value;theme();persist();}if(e.target.id==='expanded-privacy'){local.privacy=e.target.checked;persist();}});
  document.getElementById('verify-backups').onclick=async()=>{const el=document.getElementById('verify-result');el.textContent='Checking…';try{const r=await api('/api/backups/verify');el.textContent=`${r.results.filter(x=>x.ok).length}/${r.results.length} backups passed SHA-256 verification.`;}catch(e){el.textContent=e.message;}};
  render('dashboard');
})();
