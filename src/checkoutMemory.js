import {summary,LIFETIME} from '../checkout-extension/guard.js'

// In-memory only, scoped to this open app tab. Never store a merchant
// session, street address, raw text, image or another user's evidence.
const recent=new Map()
const key=t=>JSON.stringify([t.expected,t.shipping,t.route,t.covered===true,t.excluded===true])
export function checkoutDutyConflict(target,row){
  return !!(target.covered&&(target.excluded||row.duty>0) || target.excluded&&row.importIncluded)
}
let revision=0
const listeners=new Set()
export const checkoutRevision=()=>revision
export function subscribeCheckout(fn){
  listeners.add(fn)
  return ()=>listeners.delete(fn)
}
function changed(){
  revision++
  for(const fn of listeners)fn()
}
export function forgetCheckout(target){
  if(target&&recent.delete(key(target)))changed()
}
export function rememberCheckout(target,row,now=Date.now()){
  const clean=summary(row,target.expected)
  if(!clean.ok||clean.postalCode!==target.expected.postalCode||
    !['helper','tab'].includes(row.method)||target.expiry<=now)return
  if(checkoutDutyConflict(target,clean)){
    forgetCheckout(target)
    return
  }
  const id=key(target)
  if(!recent.has(id)&&recent.size>=20)recent.delete(recent.keys().next().value)
  const entry={...clean,method:row.method,at:now,until:Math.min(target.expiry,now+LIFETIME)}
  recent.set(id,entry)
  changed()
  const timer=setTimeout(()=>{if(recent.get(id)===entry){recent.delete(id);changed()}},entry.until-now)
  timer.unref?.()
}
export function recentCheckout(target,now=Date.now()){
  const row=recent.get(key(target))
  if(!row||row.at>now||now>=Math.min(target.expiry,row.until))return null
  return {...row,reused:true}
}
