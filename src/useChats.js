import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './store'

const pending = turn => ['submitting', 'queued', 'running'].includes(turn.status) || (!turn.error && !turn.result)
const pause = ms => new Promise(resolve => setTimeout(resolve, ms))
const path = id => '/chats/' + encodeURIComponent(id)
const key = 'AISSISTLY-active-chat'
const activeAtStart = () => { try { return sessionStorage.getItem(key) || null } catch { return null } }
function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const b = crypto.getRandomValues(new Uint8Array(16))
  b[6] = (b[6] & 15) | 64
  b[8] = (b[8] & 63) | 128
  const h = [...b].map(n => n.toString(16).padStart(2,'0')).join('')
  return [h.slice(0,8),h.slice(8,12),h.slice(12,16),h.slice(16,20),h.slice(20)].join('-')
}

export default function useChats(onError) {
  const [activeId, setActive] = useState(activeAtStart)
  const [summaries, setSummaries] = useState([])
  const [chats, setChats] = useState({})
  const [loading, setLoading] = useState(Boolean(activeId))
  const current = useRef(activeId), alive = useRef(true), polling = useRef(new Set()), latest = useRef({})
  const deleted = useRef(new Set()), deletionChannel=useRef(null)
  const errorHandler = useRef(onError)
  errorHandler.current = onError
  function select(id) {
    current.current = id
    setActive(id)
    try { if(id) sessionStorage.setItem(key,id); else sessionStorage.removeItem(key) } catch { /* storage may be disabled */ }
  }
  function write(id, change) {
    if(deleted.current.has(id))return null
    const next = change(latest.current[id] || { id, turns:[] })
    latest.current = { ...latest.current, [id]:next }
    if(alive.current) setChats(latest.current)
    return next
  }
  function remember(summary) {
    setSummaries(old => [summary,...old.filter(row => row.id !== summary.id)].sort((a,b) => b.updatedAt.localeCompare(a.updatedAt)))
  }
  const refreshList = useCallback(async () => {
    const { chats:rows } = await api('/chats')
    if(alive.current) setSummaries(old => [...old.filter(row => !rows.some(r => r.id === row.id) && latest.current[row.id]?.turns.some(t => t.status === 'submitting' || t.transportError)), ...rows].filter(row=>!deleted.current.has(row.id)).sort((a,b) => b.updatedAt.localeCompare(a.updatedAt)))
  },[])
  function updateTurn(id, turnId, delta) {
    return write(id, chat => ({...chat,turns:chat.turns.map(t => t.id === turnId ? {...t,...delta} : t)}))
  }
  async function watch(id, turnId, jobId) {
    if(!jobId || polling.current.has(jobId)) return
    polling.current.add(jobId)
    let delay=500
    try {
      while(alive.current) {
        await pause(delay)
        if(!alive.current || deleted.current.has(id)) return
        try {
          const job = await api('/jobs/' + encodeURIComponent(jobId))
          updateTurn(id,turnId,{status:job.status,phase:job.phase,result:job.result || null,error:job.error || null})
          if(job.status === 'done' || job.status === 'error') {
            await refreshList().catch(()=>{})
            return
          }
          delay = 650
        } catch {
          // The durable turn also survives transient polling failures and job expiry.
          const saved = await api(path(id)).catch(()=>null)
          const turn = saved?.turns.find(t => t.id === turnId)
          if(turn && !pending(turn)) {
            updateTurn(id,turnId,turn)
            await refreshList().catch(()=>{})
            return
          }
          delay = Math.min(4000,delay*2)
        }
      }
    } finally { polling.current.delete(jobId) }
  }
  async function open(id) {
    if(deleted.current.has(id))return null
    select(id)
    setLoading(!latest.current[id])
    try {
      // On reload, a small in-flight submission may reach the server just after this GET.
      const chat = await api(path(id)).catch(async error=>{
        if(error.status!==404)throw error
        await pause(800)
        return api(path(id))
      })
      if(!alive.current || deleted.current.has(id)) return null
      const updated = write(id,previous => {
        const turns = chat.turns.map(t => {
          if(t.attachment && !t.attachment.data && t.request?.image)
            t={...t,attachment:{...t.attachment,data:t.request.image}}
          const old = previous.turns.find(prior => prior.id === t.id)
          if(!old) return t
          const row={...t}
          // A completed turn can omit the initial price search. A retry
          // reuses the turn ID but starts a different job.
          if(!t.priceSearch&&old.priceSearch&&t.jobId&&t.jobId===old.jobId&&
            t.direction===old.direction&&t.query===old.query)row.priceSearch=old.priceSearch
          if(old.editedResult){row.result=old.editedResult;row.editedResult=old.editedResult}
          if(old.snapshot)row.snapshot=old.snapshot
          if(pending(t) && !pending(old) && !old.transportError)Object.assign(row,{result:old.result,status:old.status,error:old.error})
          return row
        })
        return {...chat,turns:[...turns,...previous.turns.filter(t=>!turns.some(saved=>saved.id===t.id))]}
      })
      for(const t of updated.turns) if(pending(t)) watch(id,t.id,t.jobId)
      return current.current === id ? updated : null
    } catch(e) {
      if(e.status===404 && latest.current[id] && !latest.current[id].turns.some(t=>t.status==='submitting' || t.transportError))forget(id)
      else if(current.current === id && !latest.current[id]) { select(null); errorHandler.current(e.message) }
      return null
    } finally { if(current.current === id || current.current === null) setLoading(false) }
  }
  useEffect(()=>{
    alive.current=true
    const channel=typeof BroadcastChannel!=='undefined'?new BroadcastChannel('AISSISTLY-deleted-chats'):null
    deletionChannel.current=channel
    if(channel)channel.onmessage=async e=>{
      if(typeof e.data!=='string')return
      try {await api(path(e.data))}
      catch(error){if(alive.current && error.status===404)forget(e.data)}
    }
    refreshList().catch(e=>errorHandler.current(e.message))
    if(current.current) open(current.current)
    const sync=()=>{ if(document.visibilityState!=='visible')return; refreshList().catch(()=>{}); if(current.current)open(current.current) }
    document.addEventListener('visibilitychange',sync)
    return ()=>{alive.current=false;channel?.close();document.removeEventListener('visibilitychange',sync)}
  },[refreshList])
  const pendingElsewhere=summaries.some(row=>['queued','running'].includes(row.status) && !chats[row.id]?.turns.some(pending))
  useEffect(()=>{
    if(!pendingElsewhere)return
    const timer=setInterval(()=>{if(document.visibilityState==='visible')refreshList().catch(()=>{})},2000)
    return ()=>clearInterval(timer)
  },[pendingElsewhere,refreshList])
  function fresh() { select(null);setLoading(false) }
  function forget(id) {
    deleted.current.add(id)
    const next={...latest.current}
    delete next[id]
    latest.current=next
    setChats(next)
    setSummaries(rows=>rows.filter(row=>row.id!==id))
    const wasActive=current.current===id
    if(wasActive)fresh()
    return wasActive
  }
  async function remove(id) {
    try {await api(path(id),{method:'DELETE',body:'{}'})}
    catch(error){if(error.status!==404)throw error}
    const wasActive=forget(id)
    deletionChannel.current?.postMessage(id)
    return wasActive
  }
  async function submit(request, meta={}) {
    const id=current.current || uuid(), turnId=meta.retryTurn?.id || uuid()
    if(latest.current[id]?.turns.some(pending)) return
    const query=meta.displayQuery ?? request.query, attachment=meta.attachment || null
    const body={...request,mode:'chat',chatId:id,turnId,displayQuery:query,attachmentName:attachment?.name, ...(meta.retryTurn && !meta.retryTurn.transportError ? {retry:true} : {})}
    select(id)
    const now=new Date().toISOString()
    const chat=write(id,old=>({...old,title:old.title||query.slice(0,80)||attachment?.name||'Product photo',direction:request.direction,updatedAt:now,
      turns:[...old.turns.filter(t=>t.id!==turnId),{id:turnId,request,query,attachment,direction:request.direction,status:'submitting'}]}))
    remember({id,title:chat.title,direction:request.direction,updatedAt:now,turnCount:chat.turns.length,status:'queued'})
    try {
      const content=JSON.stringify(body)
      const keepalive=content.length<60000 && new Blob([content]).size<60000
      let job
      for(let attempt=0;!job;attempt++){
        if(!alive.current || deleted.current.has(id))return
        try {
          job=await api('/research',{method:'POST',body:content,keepalive})
        } catch(error) {
          if(attempt>=3 || error.status!==429 || error.retryAfter<=0 || error.retryAfter>10)throw error
          updateTurn(id,turnId,{status:'submitting',queueWait:true})
          await pause(1000*Math.max(error.retryAfter,2**attempt))
        }
      }
      const priceSearch=job.priceSearch?.query?{...job.priceSearch,jobId:job.id}:null
      updateTurn(id,turnId,{jobId:job.id,status:job.status,ahead:job.ahead,priceSearch,queueWait:false})
      await watch(id,turnId,job.id)
    } catch(e) {
      if(e.status===410){forget(id);errorHandler.current(e.message);return}
      updateTurn(id,turnId,{status:'error',error:e.message,transportError:true})
      await refreshList().catch(()=>{})
    }
  }
  return {activeId, current, chats:summaries, turns:chats[activeId]?.turns || [], detail:chats[activeId],loading,open,fresh,remove,submit,updateTurn,
    busy:chats[activeId]?.turns.some(pending) || false}
}
