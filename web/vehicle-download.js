import {readGlb} from './studio-core.js'

export function matchVehicle(index,id,config){
  const stock=index.matches[id]
  if(config==='')return stock||index.bodies?.[id]||null
  if(!stock)return null
  return index.variants[stock.name]?.find(v=>String(v.config)===config)||null
}
export async function requestVehicle(id,config,item,signal){
  const res=await fetch('/api/models/download',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({vehicle:id,config}),signal
  })
  if(!res.ok){
    const msg=await res.json().catch(()=>({}))
    throw Error(msg.error||'Download failed (HTTP '+res.status+').')
  }
  const buffer=await res.arrayBuffer()
  if(buffer.byteLength!==item.bytes)throw Error('Download did not match the listed size.')
  readGlb(buffer)
  return new File([buffer],item.name+'-'+(item.kind==='body'?'body':item.config)+'.glb',{type:'model/gltf-binary'})
}
export function setupDownloads(index,doc=document){
  const get=id=>doc.getElementById(id)
  const panel=get('vehicle-download'),button=get('download-car'),note=get('download-note')
  const vehicle=get('mc-vehicle'),config=get('model-config')
  let active,preview
  function show(selection,title,detail,problem=false){
    if(selection!==active)return
    panel.hidden=!selection.id||!problem
    panel.classList.toggle('problem',problem)
    get('download-title').textContent=title
    note.textContent=detail
    button.hidden=!selection.item&&!selection.file
    button.disabled=!!selection.busy
    button.textContent=selection.busy?'Downloading…':selection.item?.kind==='body'&&!selection.local?'Download body only':'Download model'
  }
  function refresh(){
    const id=vehicle.value
    if(active?.id!==id){
      config.replaceChildren(new Option('Default / installed',''))
      const stock=index.matches[id]
      if(stock)for(const row of index.variants[stock.name]||[])
        config.append(new Option('Configuration '+row.config,String(row.config)))
    }
    if(active?.id===id&&active.config===config.value)return
    active?.controller?.abort()
    const item=matchVehicle(index,id,config.value)
    active={id,config:config.value,item}
    if(!item)show(active,'Missing link','No matching GLB in the catalogue. Try Download packs or import a local file below.',true)
    else show(active,item.name+' · '+(item.kind==='body'?'Body only':'Configuration '+item.config),
      (item.bytes/1048576).toFixed(2)+' MB · GLB 2.0'+(item.kind==='body'?' · Some parts may be missing.':''))
  }
  function report(selection,file,local=false){
    if(active!==selection||selection.busy)return
    selection.file=file
    selection.local=local
    show(selection,'Model available',file.name+' · '+(file.size/1048576).toFixed(2)+' MB'+(selection.item?.kind==='body'&&!local?' · Body only':''))
  }
  function failed(selection,message){
    if(selection!==active||selection.busy)return
    show(selection,'Missing link',selection.item?message+' Try Download model through the local editor.':'No direct match. Try Download packs or import the matching GLB below.',true)
  }
  button.onclick=async()=>{
    const target=active
    if(!target?.id||target.busy||(!target.file&&!target.item))return
    target.busy=true
    const controller=target.controller=new AbortController()
    const timer=setTimeout(()=>controller.abort(),55000)
    show(target,'Preparing model',target.file?.name||target.item.name)
    try{
      const existing=target.file
      const file=existing||await requestVehicle(target.id,target.config,target.item,controller.signal)
      if(active!==target)return
      const a=doc.createElement('a')
      const url=URL.createObjectURL(file)
      a.href=url;a.download=file.name;a.click()
      setTimeout(()=>URL.revokeObjectURL(url),30000)
      target.file=file
      target.busy=false
      show(target,'Download requested',file.name+' · Check your browser downloads.')
      if(!existing&&preview)preview(file)
    }catch(error){
      target.busy=false
      show(target,'Missing link',(controller.signal.aborted?'Download timed out.':error.message)+' Retry or use Download packs and import the GLB below.',true)
    }finally{clearTimeout(timer)}
  }
  doc.addEventListener('vehicle-selection',refresh)
  config.addEventListener('change',refresh)
  refresh()
  return {current:()=>active,report,failed,onPreview:fn=>{preview=fn}}
}
