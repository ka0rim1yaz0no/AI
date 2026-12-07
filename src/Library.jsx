import { useEffect, useState } from 'react'
import { ArrowRight, BookOpen, Download, Files, FolderOpen, GitCompareArrows, Search } from 'lucide-react'
import { getReport, downloadReport, storageLabel } from './store'
import { normalizedSummary } from './economics'
import { directionLabel } from './TradeDesk'

const date = value => value ? new Date(value).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'}) : 'Date unavailable'
export function Library({reports,direction,onOpen,onNew,onError}) {
  const [search,setSearch]=useState('')
  const matches=reports.filter(r=>r.direction===direction && r.title.toLowerCase().includes(search.toLowerCase()))
  return <section className="page-section"><div className="section-icon"><FolderOpen/></div><h1>Saved reports</h1><p className="lead">Reopen a decision with its original inputs, evidence, and verdict.</p>
    <div className="library-bar"><label className="search"><Search size={17}/><input aria-label="Search saved reports" placeholder="Search reports" value={search} onChange={e=>setSearch(e.target.value)}/></label><small>{storageLabel}</small></div>
    {matches.length?<div className="saved-list">{matches.map(r=><div className="saved-row surface-reveal" key={r.id}><span className="tile-icon sage"><Files size={20}/></span><button className="report-name" onClick={()=>onOpen(r.id)}><b>{r.title}</b><small>{directionLabel(direction)} · {date(r.createdAt)} · Version {r.version}</small></button><button className="icon-button" title="Export report" aria-label={'Export '+r.title} onClick={async()=>{try{downloadReport(await getReport(r.id))}catch(e){onError(e.message)}}}><Download size={17}/></button><button className="icon-button" aria-label={'Open '+r.title} onClick={()=>onOpen(r.id)}><ArrowRight size={17}/></button></div>)}</div>:<div className="empty"><BookOpen/><h2>{search?'No matching reports':'Your reports live here'}</h2><p>{search?'Try another product name.':'Analyze a product and save its report to revisit your numbers.'}</p>{!search&&<button className="secondary" onClick={onNew}>Start an analysis <ArrowRight size={15}/></button>}</div>}
  </section>
}
const metrics=[['budget','Order budget'],['reserve','Cash reserve'],['moq','Supplier MOQ'],['quantity','Order quantity'],['upfront','Upfront cash'],['landedPerUnit','Landed cost / unit'],['breakEven','Break-even price'],['profitPerUnit','Profit / unit'],['orderProfit','Order profit'],['margin','Profit margin'],['roi','Return on invested cash'],['affordableQuantity','Affordable quantity'],['verdict','Verdict']]
function fmt(value,key,currency) {
  if(value==null||value==='')return 'Needs evidence'
  if(typeof value==='string' && key==='verdict')return value
  if(!Number.isFinite(Number(value)))return 'Needs evidence'
  if(['margin','roi'].includes(key))return Number(value).toFixed(1)+'%'
  if(['moq','quantity','affordableQuantity'].includes(key))return Number(value).toLocaleString()
  return new Intl.NumberFormat(undefined,{style:'currency',currency}).format(value)
}
export function Compare({reports,direction,onNew,onError}) {
  const [left,setLeft]=useState(''),[right,setRight]=useState(''),[pair,setPair]=useState([])
  const choices=reports.filter(r=>r.direction===direction)
  useEffect(()=>{let active=true;setPair([]);if(left&&right)Promise.all([getReport(left),getReport(right)]).then(v=>{if(active)setPair(v)}).catch(e=>{if(active)onError(e.message)});return()=>{active=false}},[left,right])
  const summaries=pair.map(v=>normalizedSummary(v.report,direction))
  const equal=summaries.length===2 && ['currency','channel','budget','reserve'].every(k=>summaries[0][k]===summaries[1][k])
  return <section className="page-section"><div className="section-icon"><GitCompareArrows/></div><h1>Product comparison</h1><p className="lead">Compare two saved opportunities for the same route, channel, currency, and budget.</p>
  {choices.length<2?<div className="empty"><GitCompareArrows/><h2>Save two reports to compare</h2><p>You have {choices.length} saved {choices.length===1?'report':'reports'} for {directionLabel(direction)}.</p><button className="secondary" onClick={onNew}>Research a product <ArrowRight size={15}/></button></div>:<div className="form-card"><div className="form-row">{[[left,setLeft,'First report',right],[right,setRight,'Second report',left]].map(([value,setter,label,other])=><label key={label}>{label}<select value={value} onChange={e=>setter(e.target.value)}><option value="">Choose a report</option>{choices.map(r=><option key={r.id} value={r.id} disabled={other===r.id}>{r.title} · v{r.version}</option>)}</select></label>)}</div>
  {pair.length===2&&(equal?<div className="table-wrap"><table><thead><tr><th>Metric</th>{pair.map(r=><th key={r.id}>{r.title}</th>)}</tr></thead><tbody>{metrics.map(([key,label])=><tr key={key}><th>{label}</th>{summaries.map((s,i)=><td key={i}>{fmt(s[key],key,s.currency)}</td>)}</tr>)}</tbody></table></div>:<p className="notice">These reports use different assumptions. Match the currency, selling channel, budget, and reserve in their calculators, then save new versions.</p>)}</div>}</section>
}
