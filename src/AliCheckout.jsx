import {useEffect,useMemo,useRef,useState,useSyncExternalStore} from 'react'
import {checkoutSession as share} from './checkoutSession.js'
import {useMarketplacePrices} from './marketplacePriceState.js'
import {LIFETIME,PREFIX,summary} from '../checkout-extension/guard.js'
import {checkoutTargets} from './checkoutTargets.js'
import {readAliOrder} from './aliOrderReader.js'
import {checkoutRevision,subscribeCheckout,forgetCheckout,recentCheckout,rememberCheckout,checkoutDutyConflict} from './checkoutMemory.js'
import {checkoutComparison,privateTotal,tiedCheckout} from './checkoutComparison.js'

const usd=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'})
const money=value=>usd.format(value)
function mismatchNote(expected,amount,pasted=false){
  return (pasted?'Copied summary':'AliExpress preview')+' shows import charges included at '+money(amount)+
    '. That preview cannot verify the '+money(expected.price)+' offer to '+expected.postalCode+'.'
}
export function SharingStatus(){
  const session=useSyncExternalStore(share.subscribe,share.snapshot)
  if(!session)return null
  return <aside className="ali-connection" aria-label="Checkout tab connection">
    <span>Checkout tab connected · This page only</span>
    <button type="button" onClick={share.disconnect}>Stop sharing</button>
  </aside>
}
function send(type,data={}){
  window.postMessage({type:PREFIX+type,...data},location.origin)
}

function OrderResult({row,target,clear}){
  const {expected}=target
  const confirmed=privateTotal(target,row)
  return <>
    <div className="price-board-heading">
      <span>{confirmed?'Checkout total · ZIP '+row.postalCode:'Order preview'}</span>
      <strong>{money(row.total)}</strong>
    </div>
    <small>{row.reused&&'Recent match · '}{row.method==='tab'?'Shared tab · Screen read':row.method==='helper'?'Read from AliExpress':'Pasted summary'} · {new Date(row.at).toLocaleString()} · USD</small>
    <dl>
      <div><dt>Item × {row.quantity}</dt><dd>{money(row.item)}</dd></div>
      <div><dt>Shipping</dt><dd>{money(row.shipping)}</dd></div>
      <div><dt>{confirmed?.taxEvidence?<a href={target.tax.recordUrl} target="_blank" rel="noopener noreferrer">Oregon general sales tax</a>:'Tax'}</dt>
        <dd>{confirmed?money(confirmed.salesTax):row.tax===null?'No separate line':money(row.tax)}</dd></div>
      <div><dt>Import charges</dt><dd>{row.importIncluded?'Included':money(row.duty)}</dd></div>
    </dl>
    {!confirmed && <small>{checkoutDutyConflict(target,row)?'The seller and checkout disagree about duty. This preview is excluded from the ranking.':
      row.postalCode&&row.method!=='paste'?'No tax line or applicable tax rule. Excluded from checkout ranking.':
      row.postalCode?'Summary lists ZIP '+row.postalCode+'. Pasted figures are self-reported.':
      'ZIP '+expected.postalCode+' unconfirmed. Select your shipping address on AliExpress for the final amount.'}</small>}
    <button type="button" className="checkout-action" onClick={clear}>Clear preview</button>
  </>
}

function SellerSummary({target,estimate}){
  const {expected,quote:q,shipping,covered}=target
  if(q)return <>
    <div className="price-board-heading">
      <span>{q.publishedDelivery?'Published delivery':'Checkout total'} · ZIP {expected.postalCode}</span>
      <strong>{money(q.total)}</strong>
    </div>
    <small>Item {money(q.price)} × {q.quantity} · Shipping {q.shippingIncluded?'included':money(q.shippingEstimate)}
      {' · Tax '}{q.taxIncluded?'included':money(q.salesTax)} · Import charges {q.dutyIncluded?'included':money(q.duty)}</small>
    <small>Checked {new Date(q.checkedAt).toLocaleString()} · {q.shippingService||'AliExpress'}</small>
  </>
  const tax=target.tax
  const items=Math.round(expected.price*100)*expected.quantity
  const amount=estimate?.total??estimate?.subtotal??(items+Math.round((shipping??0)*100))/100
  return <>
    <div className="price-board-heading">
      <span>{shipping==null?'Items only':estimate?.kind==='estimate'?'US delivery estimate':estimate?.kind==='subtotal'?'Known subtotal':'Item + US shipping'}</span>
      <strong>{money(amount)}</strong>
    </div>
    <dl>
      <div><dt>Item × {expected.quantity}</dt><dd>{money(items/100)}</dd></div>
      <div><dt>{target.route||'US shipping'}</dt><dd>{shipping!=null?money(shipping):'No US rate'}</dd></div>
      <div><dt>{tax?<a href={tax.recordUrl} target="_blank" rel="noopener noreferrer">Oregon general sales tax</a>:'Sales tax'}</dt>
        <dd>{tax?money(tax.amount):'No applicable rate'}</dd></div>
      <div><dt>Import charges</dt><dd>{covered?'Included':target.excluded?
        estimate?.duty!=null?money(estimate.duty)+' estimated':'Paid separately':'Inclusion unconfirmed'}</dd></div>
    </dl>
    {shipping!=null&&!covered&&!target.excluded&&<small>No duty added to the subtotal.
      {estimate?.ifDutyExtra&&<> If billed separately, <a href={estimate.lineUrl} target="_blank" rel="noopener noreferrer">estimated duty {money(estimate.ifDutyExtra.duty)}</a> brings it to {money(estimate.ifDutyExtra.total)} before carrier or entry fees.</>}</small>}
    <small>ZIP {expected.postalCode} · {shipping!=null?'US rate only. ':''}Address-specific checkout unconfirmed.</small>
    <small>Checked {new Date(target.checked).toLocaleString()}{tax&&' · Tax rule checked '+new Date(tax.checkedAt).toLocaleDateString()}</small>
  </>
}

// The preliminary price table and finished research use different React
// trees. Keep the short-lived check with the lookup backing both tables.
export function useAliCheckout(result,selectedUrl,onSelection){
  const [clock,setClock]=useState(0)
  const version=useSyncExternalStore(subscribeCheckout,checkoutRevision)
  const targets=useMemo(()=>checkoutTargets(result?.supplier,result?.customs,Date.now(),{includeStores:true}),[result,clock])
  const comparison=useMemo(()=>checkoutComparison(targets,result?.customs),[targets,result,version])
  const session=useSyncExternalStore(share.subscribe,share.snapshot)
  const [binding,setBinding]=useState(null)
  const manual=selectedUrl&&comparison.entries.find(e=>e.target.expected.url===selectedUrl)
  const specified=!!manual
  const pinned=session&&binding?.session===session&&tiedCheckout(comparison.entries,binding)
  const choice=manual||pinned||comparison.entries[0]
  const target=choice?.target
  const {expected,expiry}=target||{}
  const [ready,setReady]=useState(false)
  const [observed,setObserved]=useState(null)
  const row=observed?.owner===target?observed?.row:null
  const setRow=value=>setObserved(value?{owner:target,row:value}:null)
  const [status,setStatus]=useState('')
  const [difference,setDifference]=useState(null)
  const otherPrice=difference&&difference.owner===target?difference.message:''
  function noteDifferentPrice(amount,pasted=false){
    if(!pasted)forgetCheckout(target)
    setRow(null)
    setStatus('')
    setDifference({owner:target,message:mismatchNote(expected,amount,pasted)})
    if(!pending.current)setUntil(Date.now()+LIFETIME)
  }
  const [until,setUntil]=useState(null)
  const pending=useRef(null)
  const capture=useRef(null)
  const [scanning,setScanning]=useState(false)
  const field=useRef(null)
  const expires=until?Math.min(expiry,until):expiry
  const [expired,setExpired]=useState(false)
  const [recheck,setRecheck]=useState(0)
  const panel=useRef(null)
  useEffect(()=>{if(!session)setBinding(null)},[session])

  // Rerank at the earliest quote expiry, including unselected sellers.
  // A manual choice follows its SKU link if the order changes.
  useEffect(()=>{
    if(!Number.isFinite(comparison.until))return
    const expire=()=>{if(Date.now()>=comparison.until)setClock(n=>n+1)}
    const timer=setTimeout(expire,Math.max(0,comparison.until-Date.now()+20))
    document.addEventListener('visibilitychange',expire)
    window.addEventListener('focus',expire)
    return ()=>{
      clearTimeout(timer)
      document.removeEventListener('visibilitychange',expire)
      window.removeEventListener('focus',expire)
    }
  },[comparison.until])

  function clear(){
    capture.current?.abort()
    capture.current=null
    setScanning(false)
    pending.current=null
    setRow(null)
    setDifference(null)
    setUntil(null)
    setStatus('')
    if(field.current)field.current.value=''
  }
  useEffect(()=>{
    clear()
    setExpired(false)
    if(!expected)return
    const previous=!target.quote&&recentCheckout(target)
    if(previous){setRow(previous);setUntil(previous.until)}
    function receive(event){
      if(event.source!==window||event.origin!==location.origin)return
      const data=event.data
      if(data?.type===PREFIX+'READY')setReady(true)
      if(data?.type!==PREFIX+'RESULT'||!pending.current||data.id!==pending.current.id||
        Date.now()>=Math.min(expiry,pending.current.until))return
      const result=summary(data.result,expected)
      if(result.includedAtOtherPrice){noteDifferentPrice(result.includedAtOtherPrice);return}
      setDifference(null)
      const observation=result.ok?{...result,at:Date.now(),method:'helper'}:null
      forgetCheckout(target)
      if(observation)rememberCheckout(target,observation)
      setRow(observation)
      setStatus(result.ok?'':result.reason)
    }
    window.addEventListener('message',receive)
    send('PING')
    return ()=>{
      capture.current?.abort()
      window.removeEventListener('message',receive)
    }
  },[target,expected,expiry])
  useEffect(()=>{
    if(!expected)return
    function check(){
      if(Date.now()<expires)return
      clear()
      if(Date.now()>=expiry)setExpired(true)
      else if(session)setRecheck(n=>n+1)
      else setStatus('The last private preview expired. Showing current listing data.')
    }
    const timer=setTimeout(check,Math.max(0,expires-Date.now()+50))
    document.addEventListener('visibilitychange',check)
    return ()=>{clearTimeout(timer);document.removeEventListener('visibilitychange',check)}
  },[expires,expiry,expected,session])

  function connect(){
    clear()
    forgetCheckout(target)
    if(Date.now()>=expiry){setExpired(true);return}
    const id=crypto.randomUUID()
    pending.current={id,until:Date.now()+LIFETIME}
    setUntil(pending.current.until)
    setStatus('Waiting for the matching checkout in the new tab. Leave this report open.')
    send('START',{id,expected})
  }
  async function linkTab(){
    if(capture.current||session||target.quote)return
    clear()
    const control=new AbortController()
    capture.current=control
    setScanning(true)
    setStatus('Choose the AliExpress checkout tab in the browser picker.')
    try{
      const stream=await navigator.mediaDevices.getDisplayMedia({
        video:{displaySurface:'browser',frameRate:{max:3}},audio:false,
        selfBrowserSurface:'exclude',surfaceSwitching:'exclude',monitorTypeSurfaces:'exclude'
      })
      if(control.signal.aborted||Date.now()>=expiry||share.snapshot()){
        stream.getTracks().forEach(t=>t.stop())
        return
      }
      if(!share.connect(stream))setStatus('Only a single browser tab can be connected.')
    }catch{
      if(!control.signal.aborted)setStatus('No tab connected. The automatic price check still works.')
    }finally{
      if(capture.current===control){capture.current=null;setScanning(false)}
    }
  }

  // One active checkout at a time. Only run when the latest product panel
  // opens, a quote expires or the user returns. The video track stays disabled in between.
  useEffect(()=>{
    // A previously authorized tab can still check this offer even if a
    // helper is installed. A pending helper request always owns its check.
    if(!session||!expected||target.quote||expired)return
    let timer,active
    async function inspect(returning){
      const panels=document.querySelectorAll('.ali-checkout')
      const alternates=specified?[]:targets.filter(t=>t!==target&&!t.quote&&t.expiry>Date.now()&&
        t.expected.variant===expected.variant).map(t=>t.expected)
      if(document.hidden||!panel.current||panel.current!==panels[panels.length-1]||
        !panel.current.getClientRects().length||capture.current||pending.current||
        field.current?.value||Date.now()>=expiry||
        recentCheckout(target)&&!returning)return
      const control=new AbortController()
      const release=share.acquire(session,control)
      if(!release)return
      active=control
      capture.current=control
      const valid=()=>!control.signal.aborted&&capture.current===control&&Date.now()<expiry&&!document.hidden
      const finish=()=>{release();if(capture.current===control){
        capture.current=null;setScanning(false)
        if(control.signal.aborted)setStatus('')
      }}
      control.signal.addEventListener('abort',finish,{once:true})
      const limit=setTimeout(()=>control.abort(),45000)
      setScanning(true)
      setStatus('Checking the connected tab on this device…')
      try{
        const {inspectSharedTab}=await import('./checkoutTab.js')
        if(!valid())return
        const read=await inspectSharedTab(session.stream,expected,control.signal,
          s=>{if(valid())setStatus(s)},{keepConnected:true,alternates})
        if(!valid())return
        if(read?.ok||read?.includedAtOtherPrice){
          const bound=read.matchedLink?targets.find(t=>t.expected.url===read.matchedLink):target
          if(!bound||bound.expiry<=Date.now())return
          setBinding({session,expected:bound.expected,route:bound.route,shipping:bound.shipping,
            covered:bound.covered,excluded:bound.excluded})
          if(read.matchedLink&&read.includedAtOtherPrice){
            // Recheck the identified listing if it ties for first. Do not
            // assign this preview to the currently displayed listing.
            forgetCheckout(bound)
            setStatus('The preview matches a different listing at this store. Its charges are excluded.')
            return
          }
        }
        if(read?.includedAtOtherPrice){noteDifferentPrice(read.includedAtOtherPrice);return}
        if(!read?.ok){
          setStatus('No matching private checkout visible. The public prices are shown above.')
          return
        }
        const {matchedLink,...amounts}=read
        setDifference(null)
        const observation={...amounts,method:'tab',at:Date.now()}
        if(matchedLink){
          const index=targets.findIndex(t=>t.expected.url===matchedLink&&t.expiry>observation.at)
          if(index<0){setStatus('The matching seller price expired.');return}
          rememberCheckout(targets[index],observation)
          setStatus('Compared the matching seller with the current offers.')
          return
        }
        // A new address-free preview cannot renew the previous ZIP match.
        if(observation.postalCode!==expected.postalCode)forgetCheckout(target)
        rememberCheckout(target,observation)
        setUntil(observation.at+LIFETIME)
        setRow(observation)
        setStatus('')
      }catch{
        if(valid())setStatus('The connected tab could not be read.')
      }finally{
        clearTimeout(limit)
        control.signal.removeEventListener('abort',finish)
        finish()
        if(active===control)active=null
      }
    }
    function schedule(event){
      clearTimeout(timer)
      if(document.hidden){active?.abort();return}
      timer=setTimeout(()=>inspect(!!event),350)
    }
    schedule()
    document.addEventListener('visibilitychange',schedule)
    window.addEventListener('focus',schedule)
    return ()=>{
      clearTimeout(timer)
      active?.abort()
      document.removeEventListener('visibilitychange',schedule)
      window.removeEventListener('focus',schedule)
    }
  },[session,target,expected,expired,expiry,recheck,specified,targets,result])
  function checkPaste(){
    const text=field.current.value
    clear()
    if(Date.now()>=expiry){setExpired(true);return}
    const result=readAliOrder(text,expected,{quantity:expected.quantity})
    if(result.includedAtOtherPrice){noteDifferentPrice(result.includedAtOtherPrice,true);return}
    if(!result.ok){setStatus(result.reason);return}
    setUntil(Date.now()+LIFETIME)
    setRow({...result,at:Date.now(),method:'paste'})
  }
  if(!target||expired||expiry<=Date.now())return null
  return {targets,target,comparison,choice,specified,pinned:!!pinned,choose:url=>{
    setBinding(null)
    if(url!==target.expected.url&&(url||comparison.entries[0]!==choice))clear()
    onSelection(url||null)
  },
    ready,connect,clear:()=>{setBinding(null);forgetCheckout(target);clear()},checkPaste,field,row,otherPrice,status,scanning,linkTab,session,panel}
}

function SellerSelector({checkout}){
  const {comparison,choice,specified,choose}=checkout
  const {entries,mixed}=comparison
  const group=entries.filter(e=>e.group===choice.group)
  const verified=group.filter(e=>e.confirmed)
  const best=verified[0]
  const optionLabel=e=>{
    if(e.confirmed)return money(e.confirmed.total)+' total'
    if(e.estimate?.kind==='subtotal')return money(e.value)+' subtotal'
    if(e.estimate)return money(e.value)+' US estimate'
    if(e.subtotal!=null)return money(e.subtotal)+' before duty and tax'
    return money(e.value)+' goods only'
  }
  return <div className="ali-seller-selector">
    <div className="ali-selector-heading">
      <b>Regular offers · {choice.target.expected.postalCode}</b>
      <span>{verified.length} of {group.length} ZIP totals verified</span>
    </div>
    <select aria-label="Seller and option" value={choice.target.expected.url}
      onChange={e=>choose(e.target.value)}>
      {entries.map(e=><option key={e.target.expected.url} value={e.target.expected.url}>
        {optionLabel(e)} · {e.target.expected.seller} · {e.target.expected.variant}
      </option>)}
    </select>
    <small>{best?best===choice?'Lowest verified total for this option.':
      'Lowest verified total for this option is '+money(best.value)+' at '+best.target.expected.seller+'.':
      'Subtotals exclude unconfirmed duty. ZIP checkout totals take priority.'}
      {mixed&&' Other variants are listed separately.'}
      {specified&&<button className="ali-auto-choice" type="button" onClick={()=>choose('')}>Return to automatic selection</button>}
    </small>
  </div>
}

export default function AliCheckout({children}){
  const {checkout}=useMarketplacePrices()
  if(!checkout)return children
  const {target,choice,ready,connect,clear,checkPaste,field,row,status,scanning,linkTab,session,panel}=checkout
  const {expected}=target
  const tabCapable=!!navigator.mediaDevices?.getDisplayMedia && window.isSecureContext
  return <>
    <tr><th scope="row">AliExpress checkout</th><td>
      <section ref={panel} className="customs-estimate ali-checkout" aria-label="AliExpress checkout">
        <SellerSelector checkout={checkout}/>
        <div><a href={expected.url} target="_blank" rel="noopener noreferrer" onClick={event=>{
          if(!ready||row||target.quote||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return
          event.preventDefault()
          connect()
        }}>{expected.seller}</a>
          {' · '}{expected.variant} × {expected.quantity}{target.priceBasis==='standard-sale'&&' · Public sale'}</div>
        {row?<OrderResult row={row} target={target} clear={clear}/>:<>
          <SellerSummary target={target} estimate={choice.estimate}/>
          {!target.quote&&!target.publishedOnly&&(scanning?<button type="button" className="checkout-action" onClick={clear}>Stop reading</button>:<>
          {ready?<button type="button" className="checkout-action" onClick={connect}>Check on AliExpress</button>:
            tabCapable&&!session&&<details>
              <summary>Connect a private checkout (optional)</summary>
              <small>Choose a dedicated AliExpress checkout tab once. It stays connected until you stop sharing, close either tab or reload this page. Keep other activity in a separate tab.</small>
              <small>This device checks the visible order on new lookups, when you return and when a price expires. Reading pauses between checks. Images and addresses stay on your device.</small>
              <small>Keep the seller, option, ZIP and USD summary visible together. Your saved AliExpress address stays on AliExpress. No orders are placed.</small>
              <div className="checkout-actions">
                <a href={expected.url} target="_blank" rel="noopener noreferrer">Open exact item ↗</a>
                <button type="button" className="checkout-action" onClick={linkTab}>Connect until stopped</button>
              </div>
            </details>}
          <details>
            <summary>Check a copied summary instead</summary>
            <small>Copy the English text from the seller name through Total. Omit your address and payment info. This check runs only in your browser.</small>
            <textarea ref={field} aria-label="AliExpress order summary" autoComplete="off" spellCheck="false" maxLength={100000} rows={4}/>
            <button type="button" className="checkout-action" onClick={checkPaste}>Check summary</button>
          </details>
          </>)}
        </>}
        <div role="status">{status||checkout.otherPrice}</div>
      </section>
    </td></tr>
    {!row&&!target.quote&&(target.primary||!target.hasPrimary)&&children}
  </>
}
