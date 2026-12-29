import {merchant,summary} from './guard.js'
import {readAliOrder} from '../src/aliOrderReader.js'

// Never interact with the checkout. Only the isolated script in the tab
// opened for this request reads the displayed order and product quantity.
async function observe(){
  if(!merchant(location.href)||window!==window.top)return
  const task=await chrome.runtime.sendMessage({kind:'observe'})
  if(!task||Date.now()>=task.expires)return
  const {expected}=task
  let last,previous,timer,expiry
  const watcher=new MutationObserver(schedule)
  function stop(){
    watcher.disconnect()
    clearTimeout(timer)
    clearTimeout(expiry)
    document.removeEventListener('input',schedule,true)
  }
  function schedule(){
    if(!timer)timer=setTimeout(sample,500)
  }
  function sample(){
    timer=null
    if(!merchant(location.href)||Date.now()>=task.expires||!chrome.runtime.id)return stop()
    const quantities=Array.from(document.querySelectorAll('input[aria-label="product quantity"]'))
      .filter(e=>e.getBoundingClientRect().width>0)
    const row=quantities.length===1&&readAliOrder(document.body.innerText,expected,{quantity:quantities[0].value})
    const result=summary(row,expected)
    const snapshot=JSON.stringify(result)
    // AliExpress updates shipping, tax and price in separate rendering passes.
    if(snapshot!==previous){previous=snapshot;schedule();return}
    if(last===snapshot)return
    last=snapshot
    chrome.runtime.sendMessage({kind:'summary',result}).then(ok=>{if(!ok)stop()}).catch(stop)
  }
  watcher.observe(document.body,{childList:true,subtree:true,characterData:true})
  document.addEventListener('input',schedule,true)
  window.addEventListener('pagehide',stop,{once:true})
  expiry=setTimeout(stop,Math.max(0,task.expires-Date.now()))
  schedule()
}
observe().catch(()=>{})
