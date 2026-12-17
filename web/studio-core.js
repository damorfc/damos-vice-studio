export const filterItems=(rows,text,type,stars)=>rows.filter(r=>
 (!type||r.type===type)&&(!stars||stars.includes(r.id))&&
 (r.name+' '+r.id).toLowerCase().includes(text.trim().toLowerCase()))
export function toggle(list,id){return list.includes(id)?list.filter(x=>x!==id):[...list,id]}
export function readGlb(data){
 const view=new DataView(data),bad=()=>{throw Error('Invalid or incomplete GLB 2 file')}
 if(data.byteLength<20||view.getUint32(0,true)!==0x46546c67||view.getUint32(4,true)!==2||
    view.getUint32(8,true)!==data.byteLength||view.getUint32(16,true)!==0x4e4f534a)bad()
 const n=view.getUint32(12,true)
 if(n<4||n>data.byteLength-20)bad()
 const doc=JSON.parse(new TextDecoder().decode(new Uint8Array(data,20,n)))
 if(!doc.meshes?.length||doc.asset?.version!=='2.0')bad()
 for(const r of [...doc.buffers||[],...doc.images||[]])
   if(r.uri&&!r.uri.startsWith('data:'))throw Error('Choose a self-contained GLB with embedded resources')
 return doc
}
export function modelList(assets,group){
 return assets.filter(x=>x.group.startsWith(group)&&/^\/model-library\/[\w-]+\/[\w-]+\.glb$/.test(x.url))
}
export function profile(summary,who){
 const row=summary?.skills?.characters?.[who]
 return row?Object.entries(row).filter(([key])=>['strength','cardio','focus','healthBar','staminaBar','specialMeter'].includes(key)):[]
}
export function styleItem(items,piece){
 return items.some(x=>x.id===piece.id)?items.filter(x=>x.id!==piece.id):[...items.filter(x=>x.slot!==piece.slot),piece]
}
export function outfit(rows,raw){
 if(raw?.format!=='vice-look-1'||!['lucia','jason'].includes(raw.who)||typeof raw.name!=='string'||
    !raw.name.trim()||raw.name.length>48||!Array.isArray(raw.ids)||!raw.ids.length||raw.ids.length>24)
   throw Error('Choose a named, non-empty Vice outfit.')
 const picked=raw.ids.map(id=>rows.find(x=>x.id===id&&x.who===raw.who))
 if(picked.includes(undefined)||new Set(picked.map(x=>x.slot)).size!==picked.length)throw Error('Unknown, conflicting or wrong-character pieces.')
 return {format:raw.format,name:raw.name.trim(),who:raw.who,ids:picked.map(x=>x.id)}
}
export function locationXY([x,y],bounds){
 return [(x-bounds.xMin)/(bounds.xMax-bounds.xMin),(bounds.yMax-y)/(bounds.yMax-bounds.yMin)]
}
export function checkList(rows,input){
 const ids=new Set(rows.map(r=>r.id))
 if(input?.format!=='vice-tracker-1'||!Array.isArray(input.found)||input.found.some(id=>!ids.has(id))||
    new Set(input.found).size!==input.found.length)throw Error('Invalid tracker file or unknown locations.')
 return input.found
}
export function progress(rows,found){
 const set=new Set(found),count=rows.filter(r=>set.has(r.id)).length
 return {count,total:rows.length,percent:rows.length?Math.floor(count*1000/rows.length)/10:0}
}
export function statusOf(summary){
 if(!summary||!Number.isInteger(summary.total)||!Number.isInteger(summary.failed))return ['Review','Index unavailable']
 if(!summary.total)return ['Info','No files']
 return [summary.failed?'Review':'Pass',(summary.total-summary.failed)+' / '+summary.total+' passed']
}
