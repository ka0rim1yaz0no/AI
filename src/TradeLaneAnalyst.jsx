import {lazy, Suspense, useEffect, useRef, useState} from 'react'
import {ArrowUp, Calculator, Clock3, ImagePlus, LoaderCircle, Square, X} from 'lucide-react'
import {api} from './store.js'
import {analystTopic,clearAnalystTopic,rememberTopic} from './analystTopic.js'
import {TradeLaneMarket, TradeLaneSources, oldRecord} from './TradeLaneSources.jsx'
import {RecordLink, recordDate} from './RecordLink.jsx'
import ProductSourcing from './ProductSourcing.jsx'
import MarketplacePrices, {MarketplacePriceLookup} from './MarketplacePrices.jsx'
import {restoredPriceSearch,turnPriceSearch,useMarketplacePrices} from './marketplacePriceState.js'
import {PlanRecommendation} from './BuyingPlan.jsx'
import './tradeLane.css'

const TradeLaneCalculator = lazy(()=>import('./TradeLaneCalculator.jsx'))
const ProductDataTable = lazy(()=>import('./ProductDataTable.jsx'))
const PricePreview = lazy(()=>import('./ProductDataTable.jsx').then(module=>({default:module.PricePreview})))
const CompetitorAnalysis = lazy(()=>import('./CompetitorAnalysis.jsx'))
const tabs = [['ask','Analyst'],['cost','Landed cost'],['market','Market & rules'],['find','Find sources']]
const directions = {CN_US:'China → USA', US_CN:'USA → China'}
const delay = milliseconds=>new Promise(resolve=>setTimeout(resolve,milliseconds))

function citations(records) {
  if (!Array.isArray(records) || !records.length) return null
  const links = <span className="tl-citations">{records.map((record,index)=>
    <span key={record.url+'-'+index}><RecordLink url={record.url}>{record.title || 'Source record'}</RecordLink>
      {record.date && <> · {record.dateKind ? record.dateKind+' ' : ''}{recordDate(record.date) || record.date}{(record.old || oldRecord(record.date)) && ' · Older than 90 days'}</>}</span>)}</span>
  return records.length === 1 ? links : <details className="tl-evidence"><summary>View evidence · {records.length} records</summary>{links}</details>
}

const chinaDay = new Intl.DateTimeFormat('en',{year:'numeric',month:'short',day:'numeric',timeZone:'Asia/Shanghai'})

function chartProducts(roundup) {
  const records = roundup?.records?.length ? roundup.records : roundup?.priorRecords
  if (!Array.isArray(records)) return []
  return records.filter(row=>row?.product && Number.isInteger(row.rank) && row.rank>0 && row.chartUrl && row.recordLocator
    && Number.isFinite(Date.parse(row.dateProof?.day || row.periodEnd || row.observationDate)))
}

function TrendTable({records,roundup}) {
  const [expanded,setExpanded] = useState(false)
  const list = expanded ? records : records.slice(0,6)
  const prior = !roundup.records?.length
  return <div className="tl-trends">
    <p className="tl-note">{prior ? 'Most recent earlier observations.' : 'Publisher observations for the selected period.'} Each position applies to its own chart and category.</p>
    <div className="tl-scroll" role="region" aria-label="Product chart comparison" tabIndex={0}>
      <table><caption>{prior ? 'Prior-period product rankings' : 'Dated product rankings'}</caption>
        <thead><tr><th scope="col">Product</th><th scope="col">Marketplace &amp; category</th><th scope="col">Rank &amp; signal</th><th scope="col">Date &amp; evidence</th></tr></thead>
        <tbody>{list.map(row=>{
          const observed = row.dateProof?.day || row.periodEnd || row.observationDate
          return <tr key={[row.chartUrl,row.recordLocator,row.rank].join('|')}>
            <th scope="row">{row.product}</th><td>{row.marketplace || row.retailer || row.platform}<small>{row.category}</small></td>
            <td><strong>#{row.rank}</strong><span>{row.signal || row.metric}</span></td>
            <td><time dateTime={observed}>{chinaDay.format(new Date(observed))}</time>
              <RecordLink url={row.chartUrl}>{row.platform || row.chartTitle || 'Publisher chart'}</RecordLink>
              <details><summary>View evidence</summary>
                <p>{row.metric}</p>{row.period && <p>{row.period}</p>}{row.detail && <p>{row.detail}</p>}
                <p>Record: {row.recordLocator}</p>{row.dateLocator && <p>Date: {row.dateLocator}</p>}
              </details></td>
          </tr>
        })}</tbody>
      </table>
    </div>
    {records.length>6 && <button className="tl-button" type="button" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
      {expanded ? 'Show first 6' : 'Show all '+records.length+' products'}</button>}
    {roundup.coverageNote && <p className="tl-note">{roundup.coverageNote}</p>}
  </div>
}

function LaunchTable({scope}) {
  const rows = scope.records || []
  const displayed = [], used = new Set(), categories = new Set()
  const append = (row)=>{
    const key = `${row.value}|${row.releaseDate}`
    if (used.has(key)) return
    used.add(key)
    categories.add(row.category)
    displayed.push(row)
  }
  if (scope.listRequested) for (const row of rows) {
    if (!categories.has(row.category) && displayed.length < scope.limit) append(row)
  }
  for (const row of rows) {
    if (scope.listRequested ? displayed.length >= scope.limit : row.releaseDate !== rows[0].releaseDate) break
    append(row)
  }
  displayed.sort((a,b)=>b.releaseDate.localeCompare(a.releaseDate))
  const providers = scope.marketplaces || []
  return <div className="tl-trends">
    <p className="tl-note">Launch dates checked for China from {scope.from} through {scope.to}. Marketplaces checked {providers.join(', ')}.</p>
    {displayed.length>0 && <div className="tl-scroll" role="region" aria-label="China product releases" tabIndex={0}>
      <table><caption>New products in China</caption>
        <thead><tr><th scope="col">Product</th><th scope="col">Launch date</th><th scope="col">Marketplace records</th><th scope="col">Brand evidence</th></tr></thead>
        <tbody>{displayed.map(row=>{
          const matches = row.marketplaceMatches || []
          const catalog = [...new Map((row.marketplaceCatalogMatches || []).map(match=>[match.recordUrl,match])).values()]
          const cited = new Set([...matches,...catalog].map(match=>match.marketplace))
          const channels=(row.marketplaceChannels || []).filter(market=>!cited.has(market))
          return <tr key={`${row.value}|${row.releaseDate}`}>
            <th scope="row">{row.value}<small>{row.category}</small></th>
            <td><time dateTime={row.releaseDate}>{chinaDay.format(new Date(row.releaseDate))}</time>
              <small>{{'brand-announced-date':'Brand-announced sale date','brand-sale-announcement':'Brand reported on sale by this date'}[row.launchBasis] || 'Brand-verified first sale'}</small></td>
            <td>{matches.map(match=><span key={match.recordUrl}><RecordLink url={match.recordUrl}>{match.marketplace}</RecordLink> · listing checked</span>)}
              {catalog.map(match=><span key={match.recordUrl}><RecordLink url={match.recordUrl}>{match.marketplace}</RecordLink> · exact catalog entry</span>)}
              {channels.length>0 && <small>{channels.join(', ')} · named by brand</small>}
              {!matches.length && !catalog.length && !channels.length && <small>No exact public listing matched</small>}</td>
            <td><RecordLink url={row.recordUrl}>{row.sourceName || 'Official brand record'}</RecordLink>
              <details><summary>View evidence</summary><p>{row.conditions}</p><p>{row.recordLocator}</p></details></td>
          </tr>
        })}</tbody>
      </table>
    </div>}
  </div>
}

function ResearchSection({section, charts, roundup, launch, recommendation}) {
  const showTrends = charts.length > 0 && section.title === 'Product and demand'
  const showLaunch = launch?.marketplaceAttempts?.length && section.title === 'Product and demand'
  const paragraphs = showTrends ? section.paragraphs?.filter(p=>!charts.some(row=>p.text.includes(row.product)
    && p.citations?.some(c=>c.url===row.chartUrl))) : section.paragraphs
  return <section className="tl-answer-section">
    <h3>{section.title}</h3>
    {showTrends && <TrendTable records={charts} roundup={roundup}/>}
    {showLaunch ? <LaunchTable scope={launch}/> : null}
    {showLaunch && launch.records?.length ? null : paragraphs?.length ? paragraphs.map((p,i)=>{
      const verdict=section.title==='Recommendation' && i===0 && recommendation
      const content=verdict && p.text.startsWith(verdict+'. ') ? p.text.slice(verdict.length+2) : p.text
      return <div className="tl-paragraph" key={i}>{verdict && <b className="tl-verdict" data-verdict={verdict.toLowerCase()}>{verdict}</b>}
        <p>{content}</p>{citations(p.citations)}</div>
    }) : !showTrends && <div className="tl-paragraph"><p>{section.text}</p>{citations(section.citations)}</div>}
  </section>
}

function ResearchAnswer({result,pendingPrice,onCalculate,onCheckoutEvidence,current=false,jobId}) {
  const search=result?.report?.priceSearch?.query ? result.report.priceSearch : result?.earlyPrice || pendingPrice
  return <MarketplacePriceLookup search={search && {...search,budget:search.budget??result?.planBudget}} report={result?.report} eager={current} jobId={jobId}>
    <ResearchContent result={result} pendingPrice={search} onCalculate={onCalculate} onCheckoutEvidence={onCheckoutEvidence}/>
  </MarketplacePriceLookup>
}

function ResearchContent({result,pendingPrice,onCalculate,onCheckoutEvidence}) {
  const market=useMarketplacePrices()
  if (!result) return <article className="tl-answer" aria-label="Product analysis">
    <MarketplacePrices key="prices"/>
    <Suspense fallback={null}><PricePreview search={pendingPrice}/></Suspense>
  </article>
  const {report,sections=[],sourceChecks=[]} = result
  const localAnalysis = result.modelProvider === 'local-analysis'
  const aliOnly = report?.sourceScope==='aliexpress-only'
  const hasMetrics = !aliOnly && report && (report.productOverview || report.investmentContext || report.productEvidence || report.economics || report.productQueryScope)
  const showCompetitors = !aliOnly && (hasMetrics || report?.competitorAnalysis)
  const audited = new Set(sourceChecks.filter(check=>check.url && check.reason).map(check=>check.url+'\n'+check.reason))
  const sellerAttempts = showCompetitors ? [...(report.productEvidence?.attempts || []), ...(report.costSourceChecks || [])]
    .filter(check=>!audited.has(check.url+'\n'+check.reason)) : []
  const charts = chartProducts(report?.trendRoundup)
  const compact = hasMetrics && !report.trendRoundup && !report.launchResearch
  const conflicts = compact ? (report.evidenceConflicts || []).filter(conflict=>conflict.material && conflict.status==='unresolved') : []
  const mainSections = compact ? sections.filter(section=>section.title === 'Recommendation') : sections
  const detailSections = compact ? sections.filter(section=>section.title !== 'Recommendation') : []
  const timestamp=Date.parse(result.checkedAt)
  const renderSection = (section,index) => <ResearchSection key={section.title+'-'+index} section={section} charts={charts}
    roundup={report?.trendRoundup} launch={report?.launchResearch} recommendation={result.recommendation}/>
  return <article className="tl-answer" aria-label="Product analysis">
    <header className="tl-answer-head"><div><h2>{result.title}</h2>
      <small><Clock3 size={13}/>{localAnalysis?'Local analysis':result.cached?'Cached research':'Research checked'} {Number.isFinite(timestamp) && new Intl.DateTimeFormat('en',{dateStyle:'medium',timeStyle:'short'}).format(timestamp)}
        {!localAnalysis && result.modelProvider && ' · '+(String(result.modelProvider).toLowerCase().includes('openai')?'OpenAI-assisted':'Free research')}</small></div>
      {result.calculatorInputs && <button type="button" className="tl-button" onClick={()=>onCalculate(result)}>
        <Calculator size={16}/>Send figures to calculator</button>}
    </header>
    <PlanRecommendation market={market} report={report} fallback={mainSections.slice(0,1).map(renderSection)}/>
    <MarketplacePrices key="prices"/>
    {pendingPrice&&!hasMetrics&&!aliOnly&&<Suspense fallback={null}><PricePreview search={pendingPrice}/></Suspense>}
    {aliOnly && <ProductSourcing report={report} onCheckoutEvidence={onCheckoutEvidence}/>}
    {conflicts.length>0 && <aside className="tl-warning tl-figure-conflicts" aria-label="Conflicting figures">
      <strong>Conflicting figures</strong>
      {conflicts.map(conflict=><details key={conflict.id}>
        <summary>{conflict.label}</summary>
        <p>{conflict.reason}</p>
        <ul>{(conflict.records || []).map((record,i)=><li key={i}>
          <strong>{record.value}</strong>{record.checkedAt && <> · Checked {recordDate(record.checkedAt)}</>}{' '}
          <RecordLink url={record.recordUrl}>{record.sourceName || 'Source record'}</RecordLink>
        </li>)}</ul>
        {conflict.next && <p>{conflict.next}</p>}
      </details>)}
    </aside>}
    {showCompetitors && <div className="tl-report"><Suspense fallback={<p role="status">Loading product records…</p>}>
      {hasMetrics && <ProductDataTable report={report} compact={compact} calculatorInputs={result.calculatorInputs}/>}
      {hasMetrics && <ProductSourcing report={report} onCheckoutEvidence={onCheckoutEvidence}/>}
      <CompetitorAnalysis inline analysis={report.competitorAnalysis} product={report.title || result.title} attempts={sellerAttempts}/>
    </Suspense></div>}
    {mainSections.slice(1).map(renderSection)}
    {detailSections.length>0 && <details className="tl-analysis-details"><summary>Analysis notes and sources</summary>
      {detailSections.map(renderSection)}
    </details>}
    {sourceChecks.length>0 && <details className="tl-checks"><summary>Source checks ({sourceChecks.length})</summary>
      <ul>{sourceChecks.map((source,index)=><li key={index}><RecordLink url={source.url || source.recordUrl}>{source.name || source.sourceName || source.title || 'Source record'}</RecordLink>
        {source.status && <strong> · {source.status}</strong>}{source.checkedAt && <small> · {recordDate(source.checkedAt)}</small>}
        {(source.reason || source.detail) && <p>{source.reason || source.detail}</p>}</li>)}</ul>
    </details>}
    {result.warnings?.length>0 && <div className="tl-warning">{result.warnings.map((warning,i)=><p key={i}>{warning}</p>)}</div>}
  </article>
}

function cancelJob(job) {
  return api('/tradelane/jobs/'+encodeURIComponent(job),{method:'DELETE'})
}

export default function TradeLaneAnalyst({initialDirection='CN_US'}) {
  const [direction,setDirection] = useState(directions[initialDirection] ? initialDirection : 'CN_US')
  const [tab,setTab] = useState('ask')
  const [calcVisited,setCalcVisited] = useState(false)
  const [draft,setDraft] = useState('')
  const [pageText,setPageText] = useState('')
  const [photo,setPhoto] = useState(null)
  const [reading,setReading] = useState(false)
  const [budget,setBudget] = useState('')
  const [turns,setTurns] = useState([])
  const [status,setStatus] = useState('')
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const [pendingPrice,setPendingPrice] = useState(null)
  const [openai,setOpenai] = useState(false)
  const [audit,setAudit] = useState(null)
  const [consent,setConsent] = useState(false)
  const [seed,setSeed] = useState(null)
  const active = useRef(null), readId = useRef(0), file = useRef(null), prompt = useRef(null), answer = useRef(null)
  const checkoutInput = useRef(null)
  const restore = useRef(null)
  useEffect(()=>{
    const saved=analystTopic()
    if(!saved)return
    const controller=new AbortController()
    restore.current=controller
    api('/jobs/'+encodeURIComponent(saved.id),{signal:controller.signal}).then(job=>{
      if(controller.signal.aborted)return
      const result=job.result
      const search=restoredPriceSearch(job,saved.id)
      if(!search||!directions[result.direction]){
        clearAnalystTopic()
        return
      }
      setDirection(result.direction)
      setTurns([{id:job.id,label:result.title||search.query,result:{...result,earlyPrice:search}}])
    }).catch(e=>{
      if(!controller.signal.aborted&&[403,404].includes(e.status))clearAnalystTopic()
    })
    return ()=>controller.abort()
  },[])
  useEffect(()=>{
    if (turns.length && answer.current?.getClientRects().length) {
      if (answer.current.contains(document.activeElement)) return
      answer.current.focus({preventScroll:true})
      answer.current.scrollIntoView({block:'start'})
    }
  },[turns.length])
  useEffect(()=>{
    let alive = true
    api('/tradelane/config').then(value=>{if(alive){setOpenai(Boolean(value.openaiAvailable));setAudit(value.sourceAudit)}}).catch(()=>{})
    return ()=>{
      alive=false
      readId.current++
      const work=active.current
      if (work) {
        work.cancelled=true
        if(work.job) cancelJob(work.job).catch(()=>{})
      }
    }
  },[])

  function chooseTab(id) {
    setTab(id)
    if(id==='cost')setCalcVisited(true)
  }
  function resetTopic() {
    restore.current?.abort()
    clearAnalystTopic()
    readId.current++
    setDraft('');setPageText('');setPhoto(null);setReading(false);setError('');setTurns([]);setSeed(null);setCalcVisited(false)
    setConsent(false);setStatus('');setPendingPrice(null);setBudget('')
  }
  function changeDirection(next) {
    if (direction===next || busy) return
    resetTopic();setDirection(next)
  }
  async function attach(item) {
    if(!item) return
    const current=++readId.current
    setError('')
    if (!['image/jpeg','image/png','image/webp'].includes(item.type) || item.size>4*1024*1024) {
      setPhoto(null);setReading(false);setError('Choose a JPG, PNG or WebP photo up to 4 MiB.');return
    }
    setReading(true)
    try {
      const data=await new Promise((resolve,reject)=>{
        const reader=new FileReader()
        reader.onload=()=>resolve(reader.result)
        reader.onerror=()=>reject(new Error('The photo could not be read. Choose the file again.'))
        reader.readAsDataURL(item)
      })
      if(current===readId.current)setPhoto({name:item.name,data})
    } catch(e) {if (current===readId.current){setError(e.message);setPhoto(null)}}
    finally {if(current===readId.current)setReading(false)}
  }
  async function submit(question=draft,quickBudget) {
    const text=question.trim()
    const excerpt=pageText.trim()
    if (active.current || reading || (!text && !excerpt && !photo)) return
    const query=[text || (photo?'Analyze this product photo.':'Analyze this product listing.'),excerpt && 'Pasted page text\n'+excerpt].filter(Boolean).join('\n\n')
    if (query.length>16000) {setError('Shorten the question and pasted text to 16,000 characters combined.');return}
    const budgetValue=quickBudget ?? budget
    if (budgetValue!=='' && !(Number.isFinite(Number(budgetValue)) && Number(budgetValue)>0)) {setError('Enter a budget greater than zero or leave it blank.');return}
    const work={job:null,cancelled:false}
    restore.current?.abort()
    active.current=work
    const useOpenai=Boolean(openai && consent)
    setConsent(false);setBusy(true);setError('');setPendingPrice(null);setStatus('Joining the research queue…')
    try {
      const request={query,direction,allowExternalAi:useOpenai}
      if(photo)request.image=photo.data
      if(budgetValue!=='')request.budget=Number(budgetValue)
      if(turns.length)request.previousJobId=turns[turns.length-1].id
      const job=await api('/tradelane/research',{method:'POST', body:JSON.stringify(request)})
      work.job=job.id
      if (work.cancelled) {await cancelJob(job.id);return}
      // A fresh acknowledgment may omit direction. Only reuse it as a
      // fallback after the report arrives if its scope still matches.
      const early=job.priceSearch?.query&&(!job.priceSearch.direction||job.priceSearch.direction===request.direction)
        ? {budget:request.budget,...job.priceSearch,jobId:job.id} : null
      work.hasPriceSearch=Boolean(early)
      setPendingPrice(early)
      for (;;) {
        const state=await api('/jobs/'+encodeURIComponent(job.id))
        if(work.cancelled)return
        if(state.status==='done') {
          const earlyPrice=!state.result?.report?.priceSearch?.query&&(!state.id||state.id===job.id)&&
            (!state.result?.direction||state.result.direction===direction)?
            turnPriceSearch(early,state.result?.report,direction,job.id):null
          if(state.result?.report?.priceSearch?.query||earlyPrice)rememberTopic(job.id)
          else clearAnalystTopic()
          setTurns(previous=>[...previous,{id:job.id,label:text || photo?.name || 'Pasted listing',
            result:{...state.result,planBudget:request.budget,earlyPrice}}])
          setDraft('');setPageText('');setPhoto(null);setStatus('')
          break
        }
        if(state.status==='error') throw new Error(state.error || 'Research failed. Try the question again.')
        if(state.status==='stopped'){setStatus('Research stopped.');break}
        setStatus(state.status==='queued'?'Waiting for a research worker…':'Checking product records, sales, shipping and tax…')
        await delay(850)
        if(work.cancelled)return
      }
    } catch(e) {
      if(!work.cancelled){
        work.keepPrices=work.hasPriceSearch
        setError(work.keepPrices ? 'The full report could not finish. The separate price search is shown below.' : e.message)
        setStatus('')
      }
    }
    finally {if(active.current===work && !work.cancelled){active.current=null;setBusy(false);if(!work.keepPrices)setPendingPrice(null)}}
  }
  async function stop() {
    const work=active.current
    if(!work)return
    work.cancelled=true;active.current=null;setBusy(false);setPendingPrice(null);setStatus('Research stopped.')
    if(work.job) {
      try {await cancelJob(work.job)} catch(e) {if(!active.current)setError('The server could not confirm cancellation. '+e.message)}
    }
  }
  function sendToCalculator(result) {
    setSeed({...result.calculatorInputs,name:result.calculatorInputs?.name || result.title})
    chooseTab('cost')
  }
  const market=direction==='CN_US'?'China':'the USA'
  const latest=turns.at(-1)
  const quick=[
    ['Best product trends','Which physical products are trending across different categories in '+market+'?'],
    ['Newest products','List product releases across different categories in '+market+'.'],
    ['What to sell with $2,000','What physical products could I import and sell with a $2,000 budget?',2000],
  ]
  return <div className="trade-lane">
    <header className="tl-header"><h1>TradeLane Analyst</h1>
      <div className="tl-direction" role="group" aria-label="TradeLane direction">{Object.entries(directions).map(([key,label])=>
        <button key={key} type="button" disabled={busy} aria-pressed={direction===key} onClick={()=>changeDirection(key)}>
          <span className={key==='CN_US'?'flag china':'flag usa'} aria-hidden="true"/>{label}</button>)}</div>
    </header>
    <div className="tl-tabs" role="tablist" aria-label="TradeLane views">{tabs.map(([id,label],index)=><button type="button" key={id}
      id={'tl-tab-'+id} role="tab" tabIndex={tab===id?0:-1} aria-selected={tab===id} aria-controls={'tl-view-'+id}
      onClick={()=>chooseTab(id)} onKeyDown={event=>{
        const to={ArrowLeft:(index+3)%4,ArrowRight:(index+1)%4,Home:0,End:3}[event.key]
        if(to===undefined)return
        event.preventDefault();chooseTab(tabs[to][0]);document.getElementById('tl-tab-'+tabs[to][0])?.focus()
      }}>{label}</button>)}</div>
    <div hidden={tab!=='ask'} role="tabpanel" id="tl-view-ask" aria-labelledby="tl-tab-ask">
      <section className="tl-panel tl-composer">
        <header className="tl-composer-head">
          <h2>Ask the analyst</h2>
          <div className="tl-quick">{quick.map(([label,q,b])=><button key={label} type="button" disabled={busy || reading} onClick={()=>{setDraft(q);if(b)setBudget(String(b));prompt.current?.focus()}}>{label}</button>)}</div>
        </header>
        <form onSubmit={event=>{event.preventDefault();submit()}}>
          <div className="tl-entry">
            <label className="tl-field">{latest?'Follow-up question':'Product or question'}<textarea aria-label={latest?'Follow-up question':'Product or question'} ref={prompt} value={draft} disabled={busy} rows={3} maxLength={16000}
              placeholder={latest?'Ask about '+latest.result.title+'…':'Enter a product name, website link or question…'} onChange={e=>setDraft(e.target.value)}
              onPaste={e=>{const image=Array.from(e.clipboardData.files).find(f=>f.type.startsWith('image/'));if(image){e.preventDefault();attach(image)}}}/></label>
            <div className="tl-details-row">
              <button type="button" className="tl-attach" disabled={busy} onClick={()=>file.current?.click()}><ImagePlus size={16}/>Attach photo</button>
              <input hidden ref={file} aria-label="Product photo" accept="image/jpeg,image/png,image/webp" type="file" onChange={e=>{attach(e.target.files[0]);e.target.value=''}}/>
              {reading && <span role="status" className="tl-note">Reading photo…</span>}
              {busy ? <button key="stop" type="button" className="tl-button tl-submit" onClick={event=>{event.preventDefault();stop()}}><Square size={14}/>Stop</button> :
                <button key="analyze" type="submit" className="tl-primary tl-submit" disabled={reading || (!draft.trim() && !photo && !pageText.trim())}>Analyze <ArrowUp size={16}/></button>}
            </div>
            {photo && <div className="tl-preview"><img src={photo.data} alt="Attached product"/><span>{photo.name}</span>
              <button type="button" aria-label="Remove photo" disabled={busy} onClick={()=>setPhoto(null)}><X size={15}/></button></div>}
          </div>
          <div className="tl-options">
            <label className="tl-field tl-budget">Budget in USD (optional)<input type="number" min="0.01" step="any" disabled={busy} value={budget} onChange={e=>setBudget(e.target.value)} placeholder="USD"/></label>
            <details className="tl-page-text" ref={checkoutInput}><summary>Paste text from a listing</summary>
              <p className="tl-note">For a checkout record, start with “AliExpress checkout” and include the item URL, seller, selected variant, capture date, quantity, destination, and charge breakdown.</p>
              <label className="tl-field">Page text<textarea aria-label="Page text" rows={4} maxLength={16000}
              value={pageText} disabled={busy} onChange={e=>setPageText(e.target.value)}/></label></details>
          </div>
          {openai ? <label className="tl-opt-in"><input type="checkbox" checked={consent} disabled={busy} onChange={e=>setConsent(e.target.checked)}/>
            <span>Use OpenAI for this question<small>Your input, relevant conversation context and any photo go to OpenAI. API and web search charges may apply to the configured account.</small></span></label> :
            <p className="tl-note">Free research uses public sources. OpenAI is off.</p>}
          <div className="tl-actions">
            {(latest || pendingPrice && !busy) && <button type="button" className="tl-button" disabled={busy} onClick={()=>{resetTopic();prompt.current?.focus()}}>New topic</button>}
            <span className="tl-note">20 questions per hour</span>
          </div>
        </form>
        {status && <p className="tl-status" role="status">{busy && <LoaderCircle size={16} className="tl-spin"/>}{status}</p>}
        {error && <p role="alert" className="tl-warning">{error}</p>}
      </section>
      {turns.length>1 && <details className="tl-panel tl-history"><summary>Earlier questions ({turns.length-1})</summary>
        {turns.slice(0,-1).map(turn=><details key={turn.id}><summary>{turn.label}</summary><ResearchAnswer result={turn.result} onCalculate={sendToCalculator}/></details>)}</details>}
      {(pendingPrice || latest) && <section className="tl-panel tl-result" ref={answer} tabIndex={-1} aria-label="Latest research result"><ResearchAnswer key={pendingPrice?.jobId || latest?.id}
        jobId={pendingPrice?.jobId || latest?.id} current={tab==='ask'} result={pendingPrice ? null : latest?.result} pendingPrice={pendingPrice} onCalculate={sendToCalculator} onCheckoutEvidence={()=>{
          const details = checkoutInput.current
          if (!details) return
          details.open = true
          details.querySelector('textarea')?.focus()
        }}/></section>}
    </div>
    <div hidden={tab!=='cost'} role="tabpanel" id="tl-view-cost" aria-labelledby="tl-tab-cost">{(calcVisited || tab==='cost') && <Suspense fallback={<p role="status">Opening calculator…</p>}><TradeLaneCalculator direction={direction} seed={seed}/></Suspense>}</div>
    <div hidden={tab!=='market'} role="tabpanel" id="tl-view-market" aria-labelledby="tl-tab-market">{tab==='market' && <TradeLaneMarket direction={direction} onTrends={()=>{setDraft(quick[0][1]);chooseTab('ask');requestAnimationFrame(()=>prompt.current?.focus())}}/>}</div>
    <div hidden={tab!=='find'} role="tabpanel" id="tl-view-find" aria-labelledby="tl-tab-find">{tab==='find' && <TradeLaneSources direction={direction} product={latest?.result?.title} audit={audit}/>}</div>
  </div>
}
