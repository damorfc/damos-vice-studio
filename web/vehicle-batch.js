export function plan(index,library,variants){
  const jobs=[]
  let skipped=0,bytes=0
  for(const [id,stock] of Object.entries(index.matches)){
    const items=variants?(index.variants[stock.name]||[stock]):[stock]
    for(const item of items){
      const config=variants?String(item.config):''
      if(library.configs?.[id+':'+item.config]||(!config&&library.matches[id])){
        skipped++;continue
      }
      jobs.push({id,config,item});bytes+=item.bytes
    }
  }
  for(const [id,item] of Object.entries(index.bodies||{})){
    if(library.matches[id]){skipped++;continue}
    jobs.push({id,config:'',item});bytes+=item.bytes
  }
  return {jobs,skipped,bytes}
}
export async function runQueue(jobs,install,onProgress,stop){
  let added=0,skipped=0,consecutive=0,paused=false
  const errors=[]
  for(const job of jobs){
    if(stop()){paused=true;break}
    onProgress({job,added,skipped,errors})
    try{
      const result=await install(job)
      if(result.added)added++;else skipped++
      consecutive=0
    }catch(e){
      errors.push(job.item.name+' · '+(job.config||'default')+' · '+e.message)
      if(++consecutive>=3||/HTTP (403|429)|disk space|permission/i.test(e.message)){
        paused=true;break
      }
    }
  }
  return {added,skipped,errors,paused}
}
async function install({id,config}){
  const response=await fetch('/api/models/install',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({vehicle:id,config}),signal:AbortSignal.timeout(65000)
  })
  const data=await response.json()
  if(!response.ok||typeof data.added!=='boolean')throw Error(data.error||'Installer unavailable')
  return data
}
export function setupBatch(index){
  const el=id=>document.getElementById(id)
  const start=el('download-all'),stop=el('stop-all'),variants=el('all-variants')
  const size=el('batch-size'),bar=el('batch-progress'),status=el('batch-status')
  let stopping=false,resume=false,library
  const estimate=()=>{
    if(!library)return
    const result=plan(index,library,variants.checked)
    const {jobs,bytes,skipped}=result
    const units=bytes>=1e9?(bytes/1e9).toFixed(2)+' GB':(bytes/1e6).toFixed(1)+' MB'
    size.textContent=jobs.length+' files · '+units+' remaining · '+skipped+' installed · Includes body-only references where available. Unmatched vehicles are skipped.'
    start.textContent=resume?'Resume downloads':'Download all'
    start.disabled=!jobs.length
    if(!jobs.length&&!skipped)status.textContent='Missing link. Vehicle catalogue unavailable.'
    else if(!jobs.length&&!status.textContent)status.textContent='All available files in this selection are installed.'
    return result
  }
  async function refresh(){
    try{
      const result=await fetch('/model-library.json',{cache:'no-store'})
      if(!result.ok)throw Error()
      library=await result.json()
      estimate()
    }catch{
      size.textContent='Cannot read the installed library. Reload the editor to retry.'
      start.disabled=true
    }
  }
  stop.onclick=()=>{stopping=true;stop.disabled=true;status.textContent='Stopping after the current file…'}
  variants.onchange=()=>{
    resume=false;bar.hidden=true;status.textContent='';el('batch-errors').hidden=true;estimate()
  }
  start.onclick=async()=>{
    const {jobs,bytes,skipped}=estimate()
    if(start.disabled||!jobs.length||!confirm('Install '+jobs.length+' files ('+(bytes/1e6).toFixed(1)+' MB) from Leonidapedia into this editor? Existing models will be kept.'))return
    start.disabled=variants.disabled=true;stop.hidden=stop.disabled=stopping=false
    el('batch-errors').hidden=true;bar.max=jobs.length;bar.value=0;bar.hidden=false
    try{
      const result=await runQueue(jobs,install,({job,added,skipped,errors})=>{
        bar.value=added+skipped+errors.length
        status.textContent='Downloading '+(bar.value+1)+' of '+jobs.length+' · '+job.item.name+(job.config?' / '+job.config:'')
      },()=>stopping)
      const {added,errors,paused}=result
      bar.value=added+result.skipped+errors.length
      resume=paused||!!errors.length
      status.textContent=(paused?'Paused':errors.length?'Finished with errors':'Complete')+' · '+added+' installed · '+(result.skipped+skipped)+' already installed · '+errors.length+' failed.'
      if(errors.length){
        el('batch-errors').hidden=false
        el('batch-list').textContent=errors.join('\n')
        status.textContent+=' '+errors.at(-1)+' Check the source or use Download packs.'
      }
    }catch{
      resume=true;status.textContent='Interrupted. Resume to retry missing files.'
    }finally{
      stop.hidden=true;variants.disabled=false
      await refresh()
      document.dispatchEvent(new Event('vehicle-library-updated'))
    }
  }
  refresh()
}
