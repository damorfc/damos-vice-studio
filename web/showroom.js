import {readGlb} from './studio-core.js';
import {MeshoptDecoder} from './vendor/meshoptimizer/meshopt_decoder_reference.js';
import * as THREE from './vendor/three/build/three.module.min.js';
import {GLTFLoader} from './vendor/three/examples/jsm/loaders/GLTFLoader.js';
import {OrbitControls} from './vendor/three/examples/jsm/controls/OrbitControls.js';
const $=id=>document.getElementById(id), status=$('model-status'), canvas=$('showroom-canvas');
const say=s=>status.textContent=s;
$('model-diagnostics').onclick=async()=>{const report=JSON.stringify({vehicle:$('mc-vehicle').value,configuration:$('model-config').value,status:status.textContent,browser:navigator.userAgent,canvas:[canvas.width,canvas.height]},null,2);try{await navigator.clipboard.writeText(report);$('mc-status').textContent='Diagnostics copied'}catch{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([report],{type:'application/json'}));a.download='viewer-diagnostics.json';a.click()}};
export async function start(downloads){
 const renderer=new THREE.WebGLRenderer({canvas,antialias:true,preserveDrawingBuffer:true});renderer.setPixelRatio(Math.min(devicePixelRatio,2));renderer.setSize(720,340,false);renderer.setClearColor(0x101d2b);renderer.outputColorSpace=THREE.SRGBColorSpace;
 const scene=new THREE.Scene(),camera=new THREE.PerspectiveCamera(40,720/340,.01,100),controls=new OrbitControls(camera,canvas);camera.position.set(5,3,5);controls.update();scene.add(new THREE.HemisphereLight(0xffffff,0x394a68,2));for(const pos of [[5,8,5],[-5,4,-5]]){const l=new THREE.DirectionalLight(0xffffff,3);l.position.set(...pos);scene.add(l)}
 const db=await Promise.race([new Promise((ok,no)=>{const r=indexedDB.open('midnight-models',1);r.onupgradeneeded=()=>r.result.createObjectStore('models');r.onsuccess=()=>ok(r.result);r.onerror=()=>no(r.error);r.onblocked=()=>no(Error('Storage blocked'))}).catch(()=>null),new Promise(ok=>setTimeout(()=>ok(null),1500))]);
 const memory=new Map(); function op(mode,fn){if(!db)return Promise.resolve(fn({get:k=>memory.get(k),put:(v,k)=>memory.set(k,v),delete:k=>memory.delete(k)}));return new Promise((ok,no)=>{const t=db.transaction('models',mode),r=fn(t.objectStore('models'));t.oncomplete=()=>ok(r.result);t.onerror=()=>no(t.error);t.onabort=()=>no(t.error)})}
 let model,seq=0,current='',distance=7,materials=[];
 const materialSelect=$('model-material');
 function populateMaterials(){materials=[];materialSelect.replaceChildren(new Option('Select a material',''));model?.traverse(n=>{if(n.isMesh)for(const m of (Array.isArray(n.material)?n.material:[n.material]))if(m?.color&&!materials.includes(m)){materials.push(m);materialSelect.append(new Option(m.name||'Material '+materials.length,String(materials.length-1)));}});}
 materialSelect.onchange=()=>{const m=materials[Number(materialSelect.value)];if(materialSelect.value!==''&&m)$('showroom-paint').value='#'+m.color.getHexString();};
 $('showroom-paint').addEventListener('input',()=>{const m=materials[Number(materialSelect.value)];if(materialSelect.value!==''&&m){m.color.set($('showroom-paint').value);m.needsUpdate=true;}});
 $('mc-finish').addEventListener('change',()=>{const m=materials[Number(materialSelect.value)];if(materialSelect.value!==''&&m&&'roughness' in m){const v={'Metallic':[.35,.7],'Matte':[.95,0],'Chrome':[.12,1],'Pearlescent':[.25,.5]}[$('mc-finish').value];if(v){m.roughness=v[0];m.metalness=v[1];m.needsUpdate=true;}}});
 const config=$('model-config');
 config.onchange=()=>load(true); const loader=new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
 function dispose(o){o?.traverse(n=>{n.geometry?.dispose();for(const m of (Array.isArray(n.material)?n.material:[n.material]))if(m){for(const v of Object.values(m))if(v?.isTexture)v.dispose();m.dispose()}})}
 function clear(){if(model){scene.remove(model);dispose(model);model=null;populateMaterials()}}
 let pending
 async function load(force=false,provided=null){
  const selected=downloads.current(),{id,config:variant,item}=selected
  if(!force&&id===current)return
  current=id
  const token=++seq
  pending?.abort()
  const abort=pending=new AbortController()
  const signal=AbortSignal.any?AbortSignal.any([abort.signal,AbortSignal.timeout(60000)]):AbortSignal.timeout(60000)
  clear()
  if(!id){say('Select a vehicle to preview.');return}
  const key=variant===''?id:id+':'+variant
  let file=provided,remote=!!provided,local=false,body=false
  say('Checking installed model library…')
  try{
   if(!file){
    file=await Promise.race([op('readonly',s=>s.get(key)).catch(()=>null),new Promise(ok=>setTimeout(()=>ok(null),1500))])
    local=!!file
   }
   if(token!==seq)return
   if(!file){
    const index=await fetch('/model-library.json',{cache:'no-store',signal}).then(r=>r.json())
    const asset=variant===''?index.matches[id]:index.configs?.[key]
    if(asset){
      const response=await fetch(asset.url,{signal})
      if(!response.ok)throw Error('Installed file unavailable.')
      file=new File([await response.blob()],asset.name+'.glb')
      local=!asset.body;body=!!asset.body
    }
   }
   if(token!==seq)return
   if(!file&&item){
    say('Streaming '+item.name+' live…')
    const response=await fetch('/api/models/download',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({vehicle:id,config:variant}),signal})
    if(!response.ok){
      let detail='HTTP '+response.status+'.'
      try{const j=await response.json();if(j?.error)detail=j.error}catch{}
      throw Error(detail)
    }
    const blob=await response.blob()
    if(blob.size!==item.bytes)throw Error('File size differs from the catalogue.')
    file=new File([blob],item.name+'-'+(item.kind==='body'?'body':item.config)+'.glb')
    remote=true
   }
   if(token!==seq)return
   if(!file){downloads.failed(selected,'');say('Missing link. Import a matching GLB to preview this vehicle.');return}
   say('Loading '+file.name+'…')
   const buffer=await file.arrayBuffer()
   readGlb(buffer)
   if(token!==seq)return
   downloads.report(selected,file,local)
   const gltf=await loader.parseAsync(buffer,'')
   if(token!==seq){dispose(gltf.scene);return}
   if(remote){
     try{await Promise.race([op('readwrite',s=>s.put(file,key)),new Promise(ok=>setTimeout(ok,1500))])}catch{}
   }
   if(token!==seq){dispose(gltf.scene);return}
   model=gltf.scene
   const box=new THREE.Box3().setFromObject(model),size=box.getSize(new THREE.Vector3()),center=box.getCenter(new THREE.Vector3()),max=Math.max(size.x,size.y,size.z)
   if(!Number.isFinite(max)||max<=0){clear();throw Error('Empty model')}
   model.position.sub(center);model.scale.setScalar(4/max);model.position.multiplyScalar(4/max)
   scene.add(model);populateMaterials();camera.position.set(5,3,5);controls.target.set(0,0,0);controls.update();distance=camera.position.length()
   say('Loaded '+file.name+(body||remote&&item?.kind==='body'?' · Body only':'')+' · Drag to rotate, scroll to zoom.')
  }catch(e){
   if(token!==seq)return
   clear()
   if(!file||!selected.file){
     downloads.failed(selected,e.name==='TimeoutError'?'Preview timed out.':'Preview unavailable.')
     say('Missing link. Download the model or import a local GLB.')
   }else say('The file is available but could not be displayed. '+e.message)
  }
 }
 downloads.onPreview(file=>load(true,file))
 document.addEventListener('vehicle-library-updated',()=>{if(!model)load(true)})
 $('model-file').onchange=async e=>{const f=e.target.files[0],id=$('mc-vehicle').value;const key=config.value===''?id:id+':'+config.value;e.target.value='';if(!f||!id)return;try{if(f.size>150*1024*1024)throw Error('Model exceeds 150 MB');readGlb(await f.arrayBuffer());await op('readwrite',s=>s.put(f,key));if(id===$('mc-vehicle').value)await load(true)}catch(e){say('Import failed: '+e.message)}};
 $('model-remove').onclick=async()=>{try{downloads.current().file=null;await op('readwrite',s=>s.delete($('mc-vehicle').value+(config.value===''?'':':'+config.value)));await load(true)}catch(e){say(e.message)}};
 document.addEventListener('vehicle-selection',()=>load());$('showroom-rotate').oninput=e=>{const a=Number(e.target.value)*Math.PI/180;camera.position.set(Math.sin(a)*distance,3,Math.cos(a)*distance);controls.update()};$('showroom-zoom').oninput=e=>{camera.position.normalize().multiplyScalar(distance/Number(e.target.value));controls.update()};
 $('model-retry').onclick=()=>load(true);$('model-reset').onclick=()=>{camera.position.set(5,3,5);controls.target.set(0,0,0);controls.update()};$('model-photo').onclick=()=>{if(!model){say('Load a model before taking a photo.');return}renderer.render(scene,camera);const a=document.createElement('a');a.href=canvas.toDataURL('image/png');a.download='midnight-'+current+'.png';a.click()};canvas.addEventListener('webglcontextlost',e=>{e.preventDefault();say('Graphics context lost. Reload the editor to retry.')});renderer.setAnimationLoop(()=>{if(canvas.clientWidth){const w=canvas.clientWidth,h=canvas.clientHeight;if(w&&h&&(canvas.width!==Math.round(w*renderer.getPixelRatio())||canvas.height!==Math.round(h*renderer.getPixelRatio()))){camera.aspect=w/h;camera.updateProjectionMatrix();renderer.setSize(w,h,false)}renderer.render(scene,camera)}});await load();
}
