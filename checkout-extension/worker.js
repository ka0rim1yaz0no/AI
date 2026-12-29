import {APP,LIFETIME,merchant,request,summary} from './guard.js'

const session=chrome.storage.session
const keyFor=tabId=>'checkout:'+tabId
const remove=key=>Promise.all([session.remove(key),chrome.alarms.clear(key)])

async function handle(data,sender){
  if(sender.id!==chrome.runtime.id||sender.frameId!==0||!Number.isInteger(sender.tab?.id)||
     !sender.documentId||!sender.url||sender.origin!==new URL(sender.url).origin)return false
  if(data?.kind==='start'&&sender.origin===APP){
    const task=request(data)
    if(!task)return false
    const listing=await chrome.tabs.create({url:task.expected.url,active:true})
    const key=keyFor(listing.id)
    const expires=Date.now()+LIFETIME
    await session.set({[key]:{...task,app:sender.tab.id,document:sender.documentId,expires}})
    await chrome.alarms.create(key,{when:expires})
    return true
  }
  if(!merchant(sender.url))return false
  const key=keyFor(sender.tab.id)
  const binding=(await session.get(key))[key]
  if(!binding)return false
  if(Date.now()>=binding.expires){await remove(key);return false}
  if(data?.kind==='observe'){
    await session.set({[key]:{...binding,checkoutDocument:sender.documentId}})
    return {expected:binding.expected,expires:binding.expires}
  }
  if(data?.kind!=='summary'||binding.checkoutDocument!==sender.documentId)return false
  const result=summary(data.result,binding.expected)
  try{
    await chrome.tabs.sendMessage(binding.app,{kind:'result',id:binding.id,result},{documentId:binding.document})
    return true
  }catch{
    // The original app document closed or reloaded. Never deliver to its replacement.
    await remove(key)
    return false
  }
}

chrome.runtime.onMessage.addListener((message,sender,reply)=>{
  handle(message,sender).then(reply,()=>reply(false))
  return true
})
chrome.alarms.onAlarm.addListener(({name})=>{
  if(name.startsWith('checkout:'))void session.remove(name)
})
chrome.tabs.onRemoved.addListener(async tabId=>{
  const entries=await session.get(null)
  for(const [key,binding] of Object.entries(entries)){
    if(key===keyFor(tabId)||binding.app===tabId)await remove(key)
  }
})
