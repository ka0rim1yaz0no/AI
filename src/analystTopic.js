// Per-tab pointer only. The server still checks ownership and expiry.
// Never persist prompts, photos, checkout details or monetary values here.
const key='AISSISTLY-analyst-topic'
const idPattern=/^[A-Za-z0-9_-]{1,80}$/
const offerPattern=/^https:\/\/www\.aliexpress\.(?:us|com)\/item\/\d{8,21}\.html(?:\?sku_?id=\d{8,21})?$/i

export function clearAnalystTopic(){
  try{sessionStorage.removeItem(key)}catch{/* storage disabled */}
}

export function analystTopic(){
  try{
    const entry=JSON.parse(sessionStorage.getItem(key))
    if(!entry||typeof entry.id!=='string'||!idPattern.test(entry.id)||
       !Number.isFinite(entry.at)||entry.at>Date.now()||Date.now()-entry.at>=3600000)return null
    return {id:entry.id,at:entry.at,offer:offerPattern.test(entry.offer)?entry.offer:null}
  }catch{return null}
}

export function rememberTopic(id){
  if(typeof id!=='string'||!idPattern.test(id))return clearAnalystTopic()
  try{sessionStorage.setItem(key,JSON.stringify({id,at:Date.now()}))}catch{/* storage disabled */}
}

export function rememberOffer(id,offer){
  const entry=analystTopic()
  if(!entry||entry.id!==id)return
  try{sessionStorage.setItem(key,JSON.stringify({...entry,offer:offerPattern.test(offer)?offer:null}))}catch{/* storage disabled */}
}
