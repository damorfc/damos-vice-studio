import {setupBatch} from './vehicle-batch.js'
import {setupDownloads} from './vehicle-download.js'
const status=document.getElementById('model-status')
status.textContent='Starting offline 3D engine…'
const index=await fetch('/manifest-vehicles.json',{signal:AbortSignal.timeout(10000)})
  .then(r=>{if(!r.ok)throw Error();return r.json()}).catch(()=>({matches:{},bodies:{},variants:{}}))
const downloads=setupDownloads(index)
setupBatch(index)
import('./showroom.js?v=vice301').then(m=>m.start(downloads))
  .catch(e=>{status.textContent='3D viewer unavailable. Downloads remain available. '+e.message})
