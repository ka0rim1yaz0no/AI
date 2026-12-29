import {APP,PREFIX,request,summary} from './guard.js'

let current
function send(kind,data={}){
  window.postMessage({type:PREFIX+kind,...data},APP)
}
window.addEventListener('message',event=>{
  if(event.origin!==APP||event.source!==window||location.origin!==APP||window!==window.top)return
  const data=event.data
  if(data?.type===PREFIX+'PING')return send('READY')
  if(data?.type!==PREFIX+'START'||!navigator.userActivation.isActive)return
  const task=request(data)
  if(!task||task.id===current?.id)return
  current=task
  chrome.runtime.sendMessage({kind:'start',...task}).then(ok=>{
    if(!ok)throw new Error()
  }).catch(()=>{
    if(current===task)send('RESULT',{id:task.id,result:{ok:false,reason:'Open the check again from AI/SSISTLY.'}})
  })
})
chrome.runtime.onMessage.addListener((message,sender,reply)=>{
  if(sender.id!==chrome.runtime.id||sender.tab||message?.kind!=='result'||!current||message.id!==current.id)return
  send('RESULT',{id:current.id,result:summary(message.result,current.expected)})
  reply(true)
})
