import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import {SharingStatus} from './AliCheckout.jsx'
import { flushSync } from 'react-dom'
import { ArrowLeft, ArrowRight, BookOpen, Boxes, Calculator as CalculatorIcon, ChartNoAxesCombined, Check, ChevronDown, ChevronRight, CircleHelp, CircleX, Ellipsis, LoaderCircle, FolderClosed, Globe2, Layers3, Menu, MessageSquareText, Plus, Trash2, X } from 'lucide-react'
import { gsap } from 'gsap'
import { useGSAP } from '@gsap/react'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import Lenis from 'lenis'
import 'lenis/dist/lenis.css'
import '@fontsource-variable/manrope'
import '@fontsource/ibm-plex-mono/latin-400.css'
import Calculator from './Calculator'
import Report from './Report'
import { assess } from './economics'
import { api, getReport, listReports, saveSnapshot } from './store'
import { Composer, DirectionPicker, Hero, Starters, Trends, directionLabel } from './TradeDesk'
import { Compare, Library } from './Library'
import { refreshedReport } from './refresh'
import Conversation from './Conversation'
import useChats from './useChats'
import './style.css'

gsap.registerPlugin(useGSAP, ScrollTrigger)
const TradeLaneAnalyst = React.lazy(() => import('./TradeLaneAnalyst'))
const tabs=[
  ['chat','Analyst chat',MessageSquareText],['tradelane','Product Analyst',Boxes],['calculator','Cost calculator',CalculatorIcon],['comparison','Product comparison',Layers3],['trends','Market trends',ChartNoAxesCombined],['reports','Saved reports',FolderClosed],
]
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms))
function App(){
  const [screen,setScreen]=useState(()=>location.hash==='#product-analyst'?'tradelane':'chat'),[direction,setDirection]=useState('CN_US')
  const [draft,setDraft]=useState(''),[photo,setPhoto]=useState(null),[report,setReport]=useState(null)
  const [snapshot,setSnapshot]=useState(null),[reports,setReports]=useState([])
  const [researchBusy,setBusy]=useState(false),[researchQueue,setQueue]=useState(''),[message,setMessage]=useState(''),[error,setError]=useState('')
  const [mobileNav,setMobileNav]=useState(false),[routeOpen,setRouteOpen]=useState(false),[guide,setGuide]=useState(false),[status,setStatus]=useState(null)
  const [toolsOpen,setToolsOpen]=useState(false),[reportContext,setReportContext]=useState(null)
  const [deleteTarget,setDeleteTarget]=useState(null),[deleting,setDeleting]=useState(false),[deleteError,setDeleteError]=useState('')
  const deleteDialog=useRef(null),deleteTrigger=useRef(null),deleteLock=useRef(false)
  const [externalSelected,setExternalSelected]=useState(()=>{try{return sessionStorage.getItem('aissistly.useOpenAI')==='yes'}catch{return false}})
  function selectExternal(value){setExternalSelected(value);try{sessionStorage.setItem('aissistly.useOpenAI',value?'yes':'no')}catch{/* this tab still remembers the choice */}}
  const chats=useChats(alertError), history=chats.turns
  const busy=screen==='chat'?chats.busy:researchBusy, waiting=history.at(-1)
  const phases={'waiting-model':'Waiting for the model…',generating:'Writing your answer…',research:'Checking your request…'}
  const queue=screen!=='chat'?researchQueue:waiting?.queueWait?'Research is busy. Retrying your message…':waiting?.status==='queued'&&waiting.ahead>0?'Queued · '+waiting.ahead+' ahead':phases[waiting?.phase]|| (waiting?.status==='running'?'Analyzing your message…':'Queued for analysis…')
  const lastDirection=chats.detail?.direction
  useEffect(()=>{if(lastDirection)setDirection(lastDirection)},[chats.activeId,lastDirection])
  const selectedChat=useRef(null), contextTurn=useRef(null), toolsRef=useRef(null)
  useEffect(()=>{if(!toolsOpen)return;const away=e=>{if(!toolsRef.current?.contains(e.target))setToolsOpen(false)};document.addEventListener('pointerdown',away);return()=>document.removeEventListener('pointerdown',away)},[toolsOpen])
  const composerRef=useRef(null),fileRef=useRef(null),scope=useRef(null),generation=useRef(0),activeRequest=useRef(null),selectedTurn=useRef(null),saveLock=useRef(false),guideRef=useRef(null)
  function nav(s){setScreen(s);if(s==='tradelane'||location.hash==='#product-analyst')window.history.replaceState(null,'',location.pathname+location.search+(s==='tradelane'?'#product-analyst':''));setToolsOpen(false);setMobileNav(false);setRouteOpen(false);window.scrollTo({top:0,behavior:'instant'})}
  function alertError(m){setMessage('');setError(m)}
  function notify(m){setError('');setMessage(m)}
  async function loadReports(){try{setReports(await listReports())}catch(e){alertError(e.message)}}
  useEffect(()=>{(async()=>{try{setStatus(await api('/status'));await loadReports()}catch(e){alertError(e.message)}})()},[])
  useEffect(()=>{if(!message)return;const t=setTimeout(()=>setMessage(''),4000);return()=>clearTimeout(t)},[message])
  useEffect(()=>{if(guide)guideRef.current?.showModal();else guideRef.current?.close()},[guide])
  useEffect(()=>{if(deleteTarget)deleteDialog.current?.showModal();else deleteDialog.current?.close()},[deleteTarget])
  useEffect(()=>{const close=e=>{if(e.key==='Escape'){setMobileNav(false);setRouteOpen(false);setToolsOpen(false)}};window.addEventListener('keydown',close);return()=>window.removeEventListener('keydown',close)},[])
  useEffect(()=>{
    const prefers=matchMedia('(prefers-reduced-motion: no-preference) and (pointer:fine)')
    let lenis, tick
    const stop=()=>{if(tick)gsap.ticker.remove(tick);lenis?.destroy();lenis=null}
    const start=()=>{stop();if(!prefers.matches)return;lenis=new Lenis({duration:.58,anchors:true,prevent:el=>['DIALOG','TEXTAREA','SELECT','INPUT'].includes(el.tagName)||el.hasAttribute('data-lenis-prevent')});lenis.on('scroll',ScrollTrigger.update);tick=t=>lenis?.raf(t*1000);gsap.ticker.add(tick)}
    start();prefers.addEventListener('change',start);return()=>{stop();prefers.removeEventListener('change',start)}
  },[])
  useGSAP(()=>{
    if(matchMedia('(prefers-reduced-motion: reduce)').matches)return
    const hero=scope.current.querySelector('.hero-copy')
    if(hero)gsap.from(hero.children,{y:9,opacity:0,stagger:.07,duration:.38,ease:'power2.out',clearProps:'transform,opacity'})
    scope.current.querySelectorAll('.surface-reveal').forEach((element,i)=>gsap.from(element,{y:9,opacity:0,duration:.32,delay:(i%3)*.045,scrollTrigger:{trigger:element,start:'top 99%',once:true},clearProps:'transform,opacity'}))
  },{scope,dependencies:[screen,reports.length],revertOnUpdate:true})

  function clearView(){
    generation.current++;selectedChat.current=null;selectedTurn.current=null;contextTurn.current=null;activeRequest.current=null
    setBusy(false);setQueue('');setReport(null);setSnapshot(null);setDraft('');setPhoto(null);setReportContext(null);setError('');setMessage('');nav('chat')
  }
  function fresh(){chats.fresh();clearView();requestAnimationFrame(()=>composerRef.current?.focus({preventScroll:true}))}
  async function openChat(id){clearView();const selected=await chats.open(id);if(selected?.direction)setDirection(selected.direction)}
  function requestDelete(chat,event){
    if(!chat||deleteLock.current)return
    deleteTrigger.current=event.currentTarget
    setToolsOpen(false)
    setDeleteError('');setDeleteTarget(chat)
  }
  function cancelDelete(){
    if(deleteLock.current)return
    setDeleteTarget(null)
    requestAnimationFrame(()=>{const trigger=deleteTrigger.current;if(trigger?.isConnected)trigger.focus();else toolsRef.current?.querySelector('.tools-toggle')?.focus()})
  }
  async function confirmDelete(){
    if(!deleteTarget||deleteLock.current)return
    const {id}=deleteTarget
    deleteLock.current=true;setDeleting(true);setDeleteError('')
    try{
      const wasActive=await chats.remove(id)
      setDeleteTarget(null)
      if(wasActive&&(screen==='chat'||selectedChat.current===id))clearView()
      notify('Chat deleted.')
      requestAnimationFrame(()=>{
        if(wasActive&&composerRef.current)composerRef.current.focus({preventScroll:true})
        else (scope.current?.querySelector('.recent-chat-open[aria-current="page"]')||scope.current?.querySelector('.recent-chat-open')||scope.current?.querySelector('.sidebar-new'))?.focus({preventScroll:true})
      })
    }catch(e){setDeleteError(e.message)}
    finally{deleteLock.current=false;setDeleting(false)}
  }
  async function persist(value=report,parent=snapshot,request=activeRequest.current){
    if(!value||saveLock.current)return
    saveLock.current=true
    setMessage('');setError('')
    const token=generation.current, chatId=selectedChat.current, turnId=selectedTurn.current
    try{
      const decision=assess(value,value.direction||direction)
      const saved=await saveSnapshot({...((chatId&&turnId)?{chatId,turnId}:{}),title:value.title||'Cost estimate',direction:value.direction||direction,report:{...value,decision},inputs:{query:request?.query||value.title,direction:value.direction||direction,marketFocus:request?.marketFocus,image:request?.image||undefined,economics:value.economics},verdict:decision.verdict,parentId:parent?.id||null})
      if(token===generation.current)setSnapshot(saved)
      if(chatId&&turnId)chats.updateTurn(chatId,turnId,{snapshot:saved,snapshotId:saved.id,editedResult:value,result:value})
      await loadReports();if(token===generation.current)notify('Saved report · Version '+saved.version);return saved
    }catch(e){alertError(e.message)}finally{saveLock.current=false}
  }
  async function research(raw,opts={}){
    const query=raw.trim(),image=opts.image
    if(!query&&!image)return
    const d=opts.direction||direction
    const launchQuestion=/(?:newest|latest|most recent)\s+(?:product|item|model|launch|release)|recently (?:released|launched)|launch announcement|最新产品|新品发布/i.test(query)
    if(query.length>16000){alertError('Shorten your message or attached text to 16,000 characters.');return}
    const request={query,direction:d,image,marketFocus:opts.marketFocus || (launchQuestion&&/product|launch|released|新品|产品/i.test(query)?'suppliers':undefined),previousDirection:opts.previousDirection}
    setError('')
    if(opts.chat){
      if(chats.busy||chats.loading)return
      if(opts.retryTurn)Object.assign(request,opts.retryTurn.request)
      else if(opts.contextTurnId || contextTurn.current)request.contextTurnId=opts.contextTurnId || contextTurn.current
      else if(reportContext&&!history.length&&reportContext.direction===d){
        if(reportContext.id)request.parentReportId=reportContext.id
        else if(reportContext.query)request.query=query+'\n\nProduct under discussion: '+reportContext.query
      }
      request.allowExternalAi=Boolean(status?.externalAIAvailable && externalSelected && (!request.image || status.externalImagesAvailable))
      contextTurn.current=null;setReportContext(null);selectedChat.current=null;selectedTurn.current=null
      setReport(null);setSnapshot(null);activeRequest.current=null;setDraft('');setPhoto(null);nav('chat')
      const retry=opts.retryTurn && Boolean(opts.retryTurn.request?.allowExternalAi)===request.allowExternalAi ? opts.retryTurn : undefined
      chats.submit(request,{displayQuery:opts.displayQuery??query,attachment:opts.attachment,retryTurn:retry})
      requestAnimationFrame(()=>document.querySelector('.chat-turn:last-child')?.scrollIntoView({block:'nearest'}))
      return
    }
    const token=++generation.current
    setBusy(true);setQueue('Queued for research…');activeRequest.current=request
    try{
      const job=await api('/research',{method:'POST',body:JSON.stringify(request)})
      if(token===generation.current&&job.ahead>0)setQueue('Queued · '+job.ahead+' ahead')
      while(token===generation.current){
        await pause(550)
        if(token!==generation.current)return
        const state=await api('/jobs/'+encodeURIComponent(job.id))
        if(token!==generation.current)return
        if(state.status==='error')throw new Error(state.error||'Research failed. Please try again.')
        if(state.status!=='done'){if(state.status!=='queued')setQueue('Opening sources and checking evidence…');continue}
        let value={...state.result,direction:d}
        if(opts.prior)value=refreshedReport(opts.prior,value)
        activeRequest.current={...request,query:value.query??query,previousDirection:undefined}
        if(!opts.refresh){selectedChat.current=null;selectedTurn.current=null}
        setReport(value);setSnapshot(opts.parent||null);nav('report')
        if(opts.refresh)await persist(value,opts.parent,activeRequest.current)
        return
      }
    }catch(e){if(token===generation.current)alertError(e.message)}
    finally{if(token===generation.current)setBusy(false)}
  }
  function changeDirection(d){
    setRouteOpen(false);if(d===direction)return
    const last=history.at(-1)
    const old=screen==='chat'?(last?.result?.kind==='trade'?{...last.request,query:last.result.query||last.request.query}:null):activeRequest.current
    if(screen==='chat'&&chats.busy){notify('This message is still running. Start a new chat to use another route now.');return}
    generation.current++;setBusy(false);contextTurn.current=null;setReportContext(null);setDirection(d);setReport(null);setSnapshot(null);setError('')
    if(old){
      const market=old.marketFocus==='suppliers'?(d==='CN_US'?'China':'USA'):(d==='CN_US'?'USA':'China')
      const query=old.query.replace(/^What is trending in (USA|China) for (.+ in the past \d+ days\? Focus on .+)$/,(_match,_country,scope)=>'What is trending in '+market+' for '+scope)
      research(query,{chat:screen==='chat',direction:d,image:old.image,marketFocus:old.marketFocus,previousDirection:old.direction})
    }else if(screen==='report')nav('chat')
  }
  async function openSaved(id){
    const token=++generation.current
    try{const saved=await getReport(id);if(token!==generation.current)return;setBusy(false);selectedTurn.current=null;selectedChat.current=null;setDirection(saved.direction);setSnapshot(saved);setReport({...saved.report,savedDecision:saved.report.decision,savedAt:saved.createdAt});activeRequest.current={query:saved.inputs?.query||saved.title,direction:saved.direction,image:saved.inputs?.image,marketFocus:saved.inputs?.marketFocus};nav('report')}catch(e){if(token===generation.current)alertError(e.message)}
  }
  function pick(query,attach=false){setDraft(query);nav('chat');if(attach)fileRef.current?.click();requestAnimationFrame(()=>{composerRef.current?.focus({preventScroll:true});composerRef.current?.scrollIntoView({block:'nearest'})})}
  function submitChat(){
    if(busy||(!draft.trim()&&!photo))return
    const last=history.filter(turn=>turn.result).at(-1)
    const referringToPhoto=/\b(photo|image|picture|shown|label|color|colour|material|dimension|size|in it|this one|the object)\b/i.test(draft)
    const image=photo?.data||(!photo&&referringToPhoto?last?.request.image:undefined)
    const query=photo?.text?(draft.trim()||'Analyze this file.')+'\n\n'+photo.name+'\n'+photo.text:draft
    research(query,{chat:true,image,attachment:photo,displayQuery:draft.trim()})
  }
  function priceScenario(turn,{currency,price,target}){
    const sale=`Selling price ${currency} ${price}`
    const margin=target===''?'':`; target margin ${target}%`
    research(`Estimate import cost and profit for this product. ${sale}${margin}.`,
      {chat:true,direction:turn.direction,contextTurnId:turn.id,displayQuery:`What if I sell it for ${currency} ${price}${target===''?'':` at a ${target}% target margin`}?`})
  }
  function openTurn(turn){
    if(!turn.result||turn.result.kind==='general')return
    const token=++generation.current
    selectedChat.current=chats.activeId;selectedTurn.current=turn.id;activeRequest.current=turn.request
    setDirection(turn.direction);setReport(turn.result);setSnapshot(turn.snapshot||null);nav('report')
    if(turn.snapshotId&&!turn.snapshot)getReport(turn.snapshotId).then(saved=>{
      if(token!==generation.current)return
      setSnapshot(saved);setReport({...saved.report,savedDecision:saved.report.decision,savedAt:saved.createdAt})
    }).catch(e=>alertError(e.message))
  }
  function openEvidence(turn,check) {
    flushSync(()=>openTurn(turn))
    const panel=scope.current?.querySelector('.ec-references')
    if(!panel)return
    panel.open=true
    const row=[...panel.querySelectorAll('.ec-reference-row')].find(item=>item.querySelector('summary span')?.textContent===check.sourceName)
    if(row)row.open=true
    const summary=(row||panel).querySelector('summary')
    summary?.focus({preventScroll:true})
    summary?.scrollIntoView({block:'center'})
  }
  function retryTurn(turn){research(turn.request.query,{...turn.request,chat:true,attachment:turn.attachment,displayQuery:turn.query,retryTurn:turn})}
  function updateReport(value){setReport(value);if(selectedChat.current&&selectedTurn.current)chats.updateTurn(selectedChat.current,selectedTurn.current,{result:value,editedResult:value})}
  function showReportChat(){
    if(selectedChat.current===chats.activeId&&selectedTurn.current){
      contextTurn.current=selectedTurn.current;setReportContext({direction,title:report.title})
    }else if(report){
      const source={id:snapshot?.id,direction:report.direction||direction,title:report.title,query:activeRequest.current?.query||report.query||report.title}
      chats.fresh();clearView();setDirection(source.direction);setReportContext(source)
    }
    nav('chat');requestAnimationFrame(()=>composerRef.current?.focus({preventScroll:true}))
  }
  function attachToReport(){flushSync(showReportChat);fileRef.current?.click()}
  const name=tabs.find(([id])=>id===screen)?.[1]||'Product report'
  const latestTrade=history.findLast(t=>t.result?.kind==='trade')
  function openTool(id){if(id==='calculator'&&screen==='chat'&&!report&&latestTrade?.direction===direction){selectedChat.current=chats.activeId;selectedTurn.current=latestTrade.id;activeRequest.current=latestTrade.request;setReport(latestTrade.result);setSnapshot(latestTrade.snapshot||null)}nav(id)}
  const shared={direction,report,onChange:updateReport,onSave:(value)=>persist(value?.title||value?.economics?value:report),onCalculator:()=>nav('calculator'),onRefresh:()=>{if(!busy)research(report?.offerRefreshQuery||report?.websiteScan?.seedUrl||activeRequest.current?.query||report?.title||'',{...activeRequest.current,prior:report,parent:snapshot,refresh:true})}}
  const composer=<Composer key={chats.activeId||'new'} direction={direction} onDirection={changeDirection} value={draft} onValue={setDraft} image={photo} onImage={setPhoto} onSubmit={submitChat} busy={busy||chats.loading} queue={queue} continuing={history.length>0} composerRef={composerRef} fileRef={fileRef} forceEvidence={Boolean(history.at(-1)?.result?.blockedUrl || (!history.length&&report?.blockedUrl))} onError={alertError} externalAvailable={Boolean(status?.externalAIAvailable && (!photo?.data || status?.externalImagesAvailable))} externalSelected={externalSelected} onExternalChange={selectExternal}/>
  return <div className="app-shell" ref={scope}>
    <a className="skip" href="#main">Skip to workspace</a>
    {mobileNav&&<button className="nav-scrim" aria-label="Close navigation" onClick={()=>setMobileNav(false)}/>}
    <aside className={'sidebar '+(mobileNav?'open':'')}>
      <button className="brand" onClick={()=>nav('chat')} aria-label="AI/SSISTLY home"><img src="/AISSISTLY.svg" alt=""/><span>AI<span className="brand-slash">/</span>SSISTLY</span></button>
      <div className="brand-sub">Your AI Trade Analyst</div>
      <button className="sidebar-new" onClick={fresh}><Plus size={17}/>New chat</button>
      <button className="sidebar-new lane-entry" aria-current={screen==='tradelane'?'page':undefined} onClick={()=>nav('tradelane')}><Boxes size={17}/>Product Analyst</button>
      <div className="nav-section">Recent chats</div>
      <nav aria-label="Recent chats" className="recent-chats" data-lenis-prevent>{chats.chats.map(chat=>{
        const pending=['queued','running','submitting'].includes(chat.status)
        return <div className="recent-chat-row" key={chat.id}>
          <button onClick={()=>openChat(chat.id)} aria-current={chat.id===chats.activeId?'page':undefined} className={'recent-chat-open'+(chat.id===chats.activeId?' active':'')} title={chat.title}>
            {pending?<LoaderCircle size={15} className="spin"/>:<MessageSquareText size={15}/>}<span id={'recent-title-'+chat.id}>{chat.title}</span>
          </button>
          <button className="recent-delete" aria-label="Delete chat" aria-describedby={'recent-title-'+chat.id} title={pending?'Delete after the reply finishes':'Delete chat'} disabled={pending} onClick={event=>requestDelete(chat,event)}><Trash2 size={15} aria-hidden="true"/></button>
        </div>
      })}{!chats.chats.length&&<p>Your conversations will appear here.</p>}</nav>
      <div className="sidebar-bottom"><button onClick={()=>{setMobileNav(false);setGuide(true)}}><CircleHelp size={17}/>Workspace guide</button></div>
    </aside>
    <main id="main" className={screen==='tradelane'?'lane-workspace':undefined}><header className="topbar"><div className="crumb"><button className="mobile-toggle icon-button" aria-label="Open navigation" onClick={()=>setMobileNav(true)}><Menu size={20}/></button><button className="mobile-brand" onClick={()=>nav('chat')}>AI<span>/</span>SSISTLY</button><span className="crumb-first"><Boxes size={17}/>Workspace</span><ChevronRight size={14}/><b>{name}</b></div>
      <div className="head-actions"><div className="route-control"><button className="route-toggle" aria-expanded={routeOpen} onClick={()=>{setRouteOpen(!routeOpen);setToolsOpen(false)}}><DirectionPicker compact direction={direction}/><ChevronDown size={13}/></button>{routeOpen&&<div className="route-menu">{['CN_US','US_CN'].map(d=><button key={d} onClick={()=>changeDirection(d)}>{directionLabel(d)}{d===direction&&<Check size={14}/>}</button>)}</div>}</div><span className="head-divider"/><div className="tool-control" ref={toolsRef}><button className="new-button tools-toggle" aria-label="Chat tools" aria-expanded={toolsOpen} onClick={()=>{setToolsOpen(!toolsOpen);setRouteOpen(false)}}><Ellipsis size={16}/><span>Chat tools</span></button>{toolsOpen&&<nav className="tool-menu" aria-label="Chat tools">{tabs.map(([id,label,Icon])=><button key={id} onClick={()=>openTool(id)}><Icon size={15}/>{label}</button>)}{screen==='chat'&&chats.activeId&&<button disabled={chats.busy} className="delete-chat" onClick={event=>requestDelete(chats.detail,event)}><Trash2 size={15}/>Delete this chat</button>}</nav>}</div></div></header>
      <div className="page-content">
      {screen==='chat'&&<>{chats.loading&&!history.length?<div className='chat-loading' role='status'>Opening chat…</div>:history.length?<Conversation
        turns={history} queue={queue} onReport={openTurn} onRetry={retryTurn} onEvidence={openEvidence} onScenario={priceScenario}
        onCompare={turn=>research('Compare competing sellers',{chat:true,direction:turn.direction,contextTurnId:turn.id})}
        onCategory={(turn,category)=>research('What about '+category+' specifically?',{chat:true,direction:turn.direction,contextTurnId:turn.id})}
        onChinaProducts={turn=>research('What physical products are trending in China on Taobao, Tmall and JD today?',{chat:true,direction:turn.direction,contextTurnId:turn.id})}
        onEstimate={(turn,n)=>research('Estimate import cost and profit for item '+n+' from the shortlist to '+((turn.result?.direction||turn.direction)==='US_CN'?'China':'the US')+'.',{chat:true,direction:turn.direction,contextTurnId:turn.id})}
        busy={busy||chats.busy||chats.loading} onRecheck={turn=>research('Recheck sources',{chat:true,direction:turn.direction,contextTurnId:turn.id})}
        onScanMore={turn=>research(turn.result.websiteScan.language==='zh'?'扫描更多页面':'Scan more pages',{chat:true,direction:turn.direction,contextTurnId:turn.id})}
      />:!reportContext&&<Hero direction={direction}/>}
      {reportContext&&<div className="report-context"><MessageSquareText size={16}/><span>Following up on <b>{reportContext.title}</b></span><button aria-label="Clear report context" onClick={()=>{setReportContext(null);contextTurn.current=null}}><X size={14}/></button></div>}{composer}{!history.length&&!reportContext&&!chats.loading&&<Starters onPick={pick}/>}</>}
      {screen==='tradelane'&&<React.Suspense fallback={<p role="status">Opening TradeLane Analyst…</p>}><TradeLaneAnalyst initialDirection={direction}/></React.Suspense>}
      {screen==='calculator'&&<Calculator key={direction} {...shared}/>}
      {screen==='trends'&&<Trends key={direction} direction={direction} onRun={(q,f)=>research(q,{marketFocus:f})} busy={busy} queue={queue}/>}
      {screen==='reports'&&<Library direction={direction} reports={reports} onOpen={openSaved} onNew={fresh} onError={alertError}/>}
      {screen==='comparison'&&<Compare key={direction} reports={reports} direction={direction} onNew={fresh} onError={alertError}/>}
      {screen==='report'&&report&&<><button className="backlink" onClick={showReportChat}><ArrowLeft size={15}/>Back to chat</button>{busy&&<p className="notice" role="status">{queue}</p>}{report.blockedUrl&&<div className="notice recovery"><b>Listing unavailable.</b> Continue with the product details. <button onClick={showReportChat}>Paste details</button><button onClick={attachToReport}>Upload screenshot</button></div>}<Report {...shared}/>{report.clarifications?.length>0&&<button className="secondary" onClick={showReportChat}><MessageSquareText size={16}/>Add product details</button>}</>}
      <footer><span>© {new Date().getFullYear()} Assitly</span><span><Globe2 size={13}/>Cross-border workspace</span></footer></div>
    </main>
    {(error||message)&&<div className={'toast '+(error?'failure':'')} role={error?'alert':'status'}>{error?<CircleX size={17}/>:<Check size={17}/>}<span>{error||message}</span><button aria-label="Dismiss notification" onClick={()=>{setError('');setMessage('')}}><X size={15}/></button></div>}
    <dialog ref={guideRef} className="guide" onCancel={()=>setGuide(false)} onClick={e=>{if(e.target===e.currentTarget)setGuide(false)}}><div><button className="dismiss" aria-label="Close guide" onClick={()=>setGuide(false)}><X size={19}/></button><BookOpen size={27}/><h2>Workspace guide</h2><ol><li>Choose a trade direction and enter a product, listing, or photo.</li><li>Review source dates and flag missing quotes in your report.</li><li>Edit the order in Cost calculator. Save a version before comparing it with another product.</li></ol><h3>Research connections</h3><p>{status?.searchConfigured?'Self-hosted search configured.':'Public source lookup is subject to availability.'} {status?.visionConfigured?'Local vision is configured.':'Photo identification may need a product label or dimensions.'}</p><button className="primary" onClick={()=>setGuide(false)}>Back to workspace</button></div></dialog>
    <dialog className="chat-delete-dialog" ref={deleteDialog} aria-labelledby="delete-chat-title" aria-describedby="delete-chat-description"
      onKeyDown={e=>{if(e.key==='Escape')e.stopPropagation()}} onCancel={e=>{e.preventDefault();cancelDelete()}} onClick={e=>{if(e.target===e.currentTarget)cancelDelete()}}>
      <div><h2 id="delete-chat-title">Delete chat?</h2>
        <p id="delete-chat-description">This will permanently delete <strong>“{deleteTarget?.title}”</strong> and its messages. Saved reports stay in your library.</p>
        {deleteError&&<p className="delete-error" role="alert">{deleteError}</p>}
        <div className="delete-actions"><button type="button" className="secondary" autoFocus disabled={deleting} onClick={cancelDelete}>Cancel</button>
          <button type="button" className="confirm-delete" disabled={deleting} onClick={confirmDelete}>{deleting?'Deleting…':'Delete chat'}</button></div>
      </div></dialog>
  </div>
}
createRoot(document.getElementById('root')).render(<><App/><SharingStatus/></>)
