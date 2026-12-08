import {Fragment, lazy, Suspense, useEffect, useRef, useState} from 'react'
import {ArrowRight, Calculator, Clock3, ImagePlus, LoaderCircle, Square, X} from 'lucide-react'
import {api} from './store.js'
import {RecordLink, TradeLaneMarket, TradeLaneSources, oldRecord, recordDate} from './TradeLaneSources.jsx'
import './tradeLane.css'

const TradeLaneCalculator = lazy(()=>import('./TradeLaneCalculator.jsx'))
const ProductDataTable = lazy(()=>import('./ProductDataTable.jsx'))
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

function ResearchAnswer({result,onCalculate}) {
  const {report,sections=[],sourceChecks=[]} = result
  const hasMetrics = report && (report.productOverview || report.investmentContext || report.productEvidence || report.economics || report.productQueryScope)
  const charts = chartProducts(report?.trendRoundup)
  const timestamp=Date.parse(result.checkedAt)
  return <article className="tl-answer" aria-label="Product analysis">
    <header className="tl-answer-head"><div><h2>{result.title}</h2>
      <small><Clock3 size={13}/>{result.cached?'Cached research':'Research checked'} {Number.isFinite(timestamp) && new Intl.DateTimeFormat('en',{dateStyle:'medium',timeStyle:'short'}).format(timestamp)}
        {result.modelProvider && ' · '+(String(result.modelProvider).toLowerCase().includes('openai')?'OpenAI-assisted':'Free research')}</small></div></header>
    {sections.map((section,index)=>{
      const showTrends = charts.length>0 && section.title==='Product and demand'
      const paragraphs = showTrends ? section.paragraphs?.filter(p=>!charts.some(row=>p.text.includes(row.product)
        && p.citations?.some(c=>c.url===row.chartUrl))) : section.paragraphs
      return <Fragment key={section.title+'-'+index}><section className="tl-answer-section">
      <h3>{section.title}</h3>
      {showTrends && <TrendTable records={charts} roundup={report.trendRoundup}/>}
      {paragraphs?.length ? paragraphs.map((p,i)=>{
        const verdict=section.title?.toLowerCase()==='recommendation' && i===0 && result.recommendation
        const text=verdict && p.text.startsWith(verdict+'. ') ? p.text.slice(verdict.length+2) : p.text
        return <div className="tl-paragraph" key={i}>{verdict && <b className="tl-verdict" data-verdict={verdict.toLowerCase()}>{verdict}</b>}<p>{text}</p>{citations(p.citations)}</div>
      }) : !showTrends &&
        <div className="tl-paragraph"><p>{section.text}</p>{citations(section.citations)}</div>}
    </section>
    {index===0 && hasMetrics && <div className="tl-report"><Suspense fallback={<p role="status">Loading the product table…</p>}>
      <ProductDataTable report={report}/>
      {report.competitorAnalysis && <CompetitorAnalysis analysis={report.competitorAnalysis} product={report.title} attempts={report.productEvidence?.attempts} />}
    </Suspense></div>}
    </Fragment>})}
    {sourceChecks.length>0 && <details className="tl-checks"><summary>Source checks ({sourceChecks.length})</summary>
      <ul>{sourceChecks.map((source,index)=><li key={index}><RecordLink url={source.url || source.recordUrl}>{source.name || source.sourceName || source.title || 'Source record'}</RecordLink>
        {source.status && <strong> · {source.status}</strong>}{source.checkedAt && <small> · {recordDate(source.checkedAt)}</small>}
        {(source.reason || source.detail) && <p>{source.reason || source.detail}</p>}</li>)}</ul>
    </details>}
    {result.warnings?.length>0 && <div className="tl-warning">{result.warnings.map((warning,i)=><p key={i}>{warning}</p>)}</div>}
    {result.calculatorInputs && <button type="button" className="tl-button" onClick={()=>onCalculate(result)}>
      <Calculator size={16}/>Send figures to calculator</button>}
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
  const [openai,setOpenai] = useState(false)
  const [audit,setAudit] = useState(null)
  const [consent,setConsent] = useState(false)
  const [seed,setSeed] = useState(null)
  const active = useRef(null), readId = useRef(0), file = useRef(null), prompt = useRef(null), answer = useRef(null)
  useEffect(()=>{
    if (turns.length && answer.current?.getClientRects().length) {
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
    readId.current++
    setDraft('');setPageText('');setPhoto(null);setReading(false);setError('');setTurns([]);setSeed(null);setCalcVisited(false)
    setConsent(false);setStatus('')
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
    active.current=work
    const useOpenai=Boolean(openai && consent)
    setConsent(false);setBusy(true);setError('');setStatus('Joining the research queue…')
    try {
      const request={query,direction,allowExternalAi:useOpenai}
      if(photo)request.image=photo.data
      if(budgetValue!=='')request.budget=Number(budgetValue)
      if(turns.length)request.previousJobId=turns[turns.length-1].id
      const job=await api('/tradelane/research',{method:'POST', body:JSON.stringify(request)})
      work.job=job.id
      if (work.cancelled) {await cancelJob(job.id);return}
      for (;;) {
        const state=await api('/jobs/'+encodeURIComponent(job.id))
        if(work.cancelled)return
        if(state.status==='done') {
          setTurns(previous=>[...previous,{id:job.id,label:text || photo?.name || 'Pasted listing',result:state.result}])
          setDraft('');setPageText('');setPhoto(null);setStatus('')
          break
        }
        if(state.status==='error') throw new Error(state.error || 'Research failed. Try the question again.')
        if(state.status==='stopped'){setStatus('Research stopped.');break}
        setStatus(state.status==='queued'?'Waiting for a research worker…':'Checking product records, sales, shipping and tax…')
        await delay(850)
        if(work.cancelled)return
      }
    } catch(e) {if(!work.cancelled){setError(e.message);setStatus('')}}
    finally {if(active.current===work && !work.cancelled){active.current=null;setBusy(false)}}
  }
  async function stop() {
    const work=active.current
    if(!work)return
    work.cancelled=true;active.current=null;setBusy(false);setStatus('Research stopped.')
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
    ['Newest products','Find the most recent product launches you can verify in '+market+'.'],
    ['What to sell with $2,000','What physical products could I import and sell with a $2,000 budget?',2000],
  ]
  return <div className="trade-lane">
    <header className="tl-header"><h1>TradeLane Analyst</h1>
      <div className="tl-direction" role="group" aria-label="TradeLane direction">{Object.entries(directions).map(([key,label])=>
        <button key={key} type="button" disabled={busy} aria-pressed={direction===key} onClick={()=>changeDirection(key)}>{label}</button>)}</div>
    </header>
    <div className="tl-tabs" role="tablist" aria-label="TradeLane views">{tabs.map(([id,label],index)=><button type="button" key={id}
      id={'tl-tab-'+id} role="tab" tabIndex={tab===id?0:-1} aria-selected={tab===id} aria-controls={'tl-view-'+id}
      onClick={()=>chooseTab(id)} onKeyDown={event=>{
        const to={ArrowLeft:(index+3)%4,ArrowRight:(index+1)%4,Home:0,End:3}[event.key]
        if(to===undefined)return
        event.preventDefault();chooseTab(tabs[to][0]);document.getElementById('tl-tab-'+tabs[to][0])?.focus()
      }}>{label}</button>)}</div>
    <div hidden={tab!=='ask'} role="tabpanel" id="tl-view-ask" aria-labelledby="tl-tab-ask">
      <section className="tl-panel tl-composer"><h2>Ask the analyst</h2>
        <div className="tl-quick">{quick.map(([label,q,b])=><button key={label} type="button" disabled={busy || reading} onClick={()=>{setDraft(q);if(b)setBudget(String(b));prompt.current?.focus()}}>{label}</button>)}</div>
        <form onSubmit={event=>{event.preventDefault();submit()}}>
          <label className="tl-field">{latest?'Follow-up question':'Product or question'}<textarea aria-label={latest?'Follow-up question':'Product or question'} ref={prompt} value={draft} disabled={busy} rows={3} maxLength={16000}
            placeholder={latest?'Ask about '+latest.result.title+'…':'Enter a product name, website link or question…'} onChange={e=>setDraft(e.target.value)}
            onPaste={e=>{const image=Array.from(e.clipboardData.files).find(f=>f.type.startsWith('image/'));if(image){e.preventDefault();attach(image)}}}/></label>
          <div className="tl-details-row"><div>
            <button type="button" className="tl-button" disabled={busy} onClick={()=>file.current?.click()}><ImagePlus size={17}/>Attach photo</button>
            <input hidden ref={file} aria-label="Product photo" accept="image/jpeg,image/png,image/webp" type="file" onChange={e=>{attach(e.target.files[0]);e.target.value=''}}/>
            {reading && <span role="status" className="tl-note"> Reading photo…</span>}
            {photo && <div className="tl-preview"><img src={photo.data} alt="Attached product"/><span>{photo.name}</span>
              <button type="button" aria-label="Remove photo" disabled={busy} onClick={()=>setPhoto(null)}><X size={15}/></button></div>}
          </div><label className="tl-field tl-budget">Budget in USD (optional)<input type="number" min="0.01" step="any" disabled={busy} value={budget} onChange={e=>setBudget(e.target.value)} placeholder="USD"/></label></div>
          <details className="tl-page-text"><summary>Paste text from a listing</summary><label className="tl-field">Page text<textarea aria-label="Page text" rows={4} maxLength={16000}
            value={pageText} disabled={busy} onChange={e=>setPageText(e.target.value)}/></label></details>
          {openai ? <label className="tl-opt-in"><input type="checkbox" checked={consent} disabled={busy} onChange={e=>setConsent(e.target.checked)}/>
            <span>Use OpenAI for this question<small>Your input, relevant conversation context and any photo go to OpenAI. API and web search charges may apply to the configured account.</small></span></label> :
            <p className="tl-note">Free research uses public sources. OpenAI is off.</p>}
          <div className="tl-actions">
            {busy ? <button key="stop" type="button" className="tl-button" onClick={event=>{event.preventDefault();stop()}}><Square size={14}/>Stop</button> :
              <button key="analyze" type="submit" className="tl-primary" disabled={reading || (!draft.trim() && !photo && !pageText.trim())}>Analyze <ArrowRight size={16}/></button>}
            {latest && <button type="button" className="tl-button" disabled={busy} onClick={()=>{resetTopic();prompt.current?.focus()}}>New topic</button>}
            <span className="tl-note">20 questions per hour</span>
          </div>
        </form>
        {status && <p className="tl-status" role="status">{busy && <LoaderCircle size={16} className="tl-spin"/>}{status}</p>}
        {error && <p role="alert" className="tl-warning">{error}</p>}
      </section>
      {turns.length>1 && <details className="tl-panel tl-history"><summary>Earlier questions ({turns.length-1})</summary>
        {turns.slice(0,-1).map(turn=><details key={turn.id}><summary>{turn.label}</summary><ResearchAnswer result={turn.result} onCalculate={sendToCalculator}/></details>)}</details>}
      {latest && <section className="tl-panel tl-result" ref={answer} tabIndex={-1} aria-label="Latest research result"><ResearchAnswer result={latest.result} onCalculate={sendToCalculator}/></section>}
    </div>
    <div hidden={tab!=='cost'} role="tabpanel" id="tl-view-cost" aria-labelledby="tl-tab-cost">{(calcVisited || tab==='cost') && <Suspense fallback={<p role="status">Opening calculator…</p>}><TradeLaneCalculator direction={direction} seed={seed}/></Suspense>}</div>
    <div hidden={tab!=='market'} role="tabpanel" id="tl-view-market" aria-labelledby="tl-tab-market">{tab==='market' && <TradeLaneMarket direction={direction} onTrends={()=>{setDraft(quick[0][1]);chooseTab('ask');requestAnimationFrame(()=>prompt.current?.focus())}}/>}</div>
    <div hidden={tab!=='find'} role="tabpanel" id="tl-view-find" aria-labelledby="tl-tab-find">{tab==='find' && <TradeLaneSources direction={direction} product={latest?.result?.title} audit={audit}/>}</div>
  </div>
}
