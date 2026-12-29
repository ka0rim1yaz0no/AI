import React, {useState} from 'react';
import WebsiteEvidence from './WebsiteEvidence'
import SourceQuality from './SourceQuality'
import ProductDataTable from './ProductDataTable'
import MarketplacePrices, {MarketplacePriceLookup} from './MarketplacePrices'
import ImportDecision from './ImportDecision'
import {legacyCategoryPlaceholder, ProductComparison, ProductShortlist, ProductSourceLink, selectedProductOverview} from './Conversation'
import OfferComparison from './OfferComparison'
import CompetitorAnalysis from './CompetitorAnalysis'
import SupplierRequest from './SupplierRequest'
import PlatformCoverage from './PlatformCoverage'
import Opportunity from './Opportunity'
import FreightWorksheet from './FreightWorksheet'
import {ArrowUpRight, BookOpen, Calculator as CalculatorIcon, Check, ChevronDown, ClipboardCheck, Download, ExternalLink, FileSearch, Pencil, RefreshCw, Save, ShieldCheck} from 'lucide-react';
import {activeInputs, assess, calculate, currencyText, editInput, economicsOf, fieldNames, verificationChecks} from './economics';
import './economics.css';
import {ReferenceChecks,Conflicts} from './ReferenceChecks';
import {ConversionFields,EvidencePanel,EvidenceRecord,verifiedURL} from './EvidencePanel';
import {checkedTransfer} from './referenceEvidence';
import {FigureEvidence} from './FigureEvidence';

export const dateOnly = () => new Date().toLocaleDateString('sv-SE');
const safeURL = value => {try { const url = new URL(value); return ['https:','http:'].includes(url.protocol) ? url.href : ''; } catch { return ''; }};
const stamp = value => typeof value === 'string' ? value.slice(0,10) : '';
const statuses = ['user-provided','sourced','estimated','unverified'];
const bindable = ['unitPrice','fx','freight','insurance','dutyRate','additionalRate','taxRate','fees','fulfillment','sellingPrice','sellingFee','moq','tierMin','tierMax'];

export function SourceRef({value}) {
  if (!value) return null;
  const url = safeURL(value);
  return url ? <a href={url} target="_blank" rel="noreferrer">{new URL(url).hostname} <ExternalLink size={12} aria-hidden="true"/></a> : <span>{String(value)}</span>;
}

export function EvidenceEditor({original, sources=[], directory=[],onCommit, onCancel, allowBinding=false, inputs={}}) {
  const [draft,setDraft] = useState({...original?.evidence,...original, value:original?.status==='unverified'?'':String(original?.value ?? ''),status:original?.status==='estimated'?'estimated':'user-provided',checkedAt:dateOnly(),source:original?.evidence?.recordUrl || original?.source || '',excerpt:original?.excerpt || ''});
  const [binding,setBinding] = useState(''), [numeric,setNumeric] = useState(''), [error,setError] = useState('');
  const [conversion,setConversion]=useState({});
  const update = (key,value)=>setDraft(current=>({...current,[key]:value}));
  const field = (key,label,props={})=><label className="ec-field" key={key}><span>{label}</span><input {...props} value={draft[key] ?? ''} onChange={e=>update(key,e.target.value)}/></label>;
  function submit(event) {
    event.preventDefault();
    if (!String(draft.value ?? '').trim()) return setError('Enter a value or an unresolved question.');
    if (draft.status!=='unverified' && (!draft.source?.trim() || !draft.checkedAt)) return setError('Add a source or quote reference and the date you checked it.');
    if (draft.status==='sourced') {
      const target=safeURL(draft.source);
      if(!target || !draft.excerpt?.trim() || !draft.recordLocator?.trim())return setError('Sourced evidence needs a specific opened record URL, exact record locator and supporting excerpt.');
      const parsed=new URL(target), directoryLink=directory.some(row=>row.url?.replace(/\/$/,'')===target.replace(/\/$/,''));
      if(directoryLink || (parsed.pathname==='/' && !parsed.search))return setError('A directory or homepage does not identify the exact record. Paste the specific record URL, or log your authorized capture as user-provided evidence.');
      const previouslyOpened=original?.evidence?.kind==='record' && verifiedURL(original.evidence.recordUrl)===target;
      if(!sources.some(s=>verifiedURL(s.url)===target) && !previouslyOpened)return setError('This record was not opened by the research service. Save your own opened record or capture as user-provided evidence.');
    }
    if (draft.status==='estimated' && !draft.conditions?.trim()) return setError('Explain the estimate and its assumptions under Conditions or method.');
    const sameSource=draft.source?.trim()===String(original?.evidence?.recordUrl || original?.source || '').trim();
    const changedClaim=!sameSource || ['value','recordLocator','currency','unit','variant','quantity','conditions','excerpt','effectiveDate','observationDate','expiry','country','shippingTerms','taxTreatment'].some(key=>String(draft[key]??'')!==String(original?.[key]??original?.evidence?.[key]??''));
    const revision={...draft};
    if (changedClaim) {
      for (const key of ['quality','evidence','recordType','sourceKind','sourceName','publisher','recordUrl','exactUrl','evidenceUrl','observedValue','dimensions','publicationDate','pageModifiedDate']) delete revision[key];
      if (!sameSource) {
        for (const key of ['validFrom','validUntil','expiresAt','priceValidUntil','validThrough','validityStatus','availabilityStatus','actionablePrice','siteField']) delete revision[key];
      }
      if (revision.status==='sourced') revision.status='user-provided';
    } else if (revision.quality?.checkedAt) revision.checkedAt=revision.quality.checkedAt;
    let transfer;
    if (binding) {
      if (!numeric.trim() || !Number.isFinite(Number(numeric)) || Number(numeric)<0) return setError('Enter the nonnegative numeric value to use in the calculator.');
      if (draft.status==='unverified') return setError('Verify the figure before using it in the calculator.');
      if (draft.expiry && draft.expiry<(inputs.entryDate>dateOnly()?inputs.entryDate:dateOnly())) return setError('This quote has expired. Record a current quote before using it.');
      if (!draft.unit?.trim() || !draft.conditions?.trim()) return setError('Add the unit and applicable conditions before transferring the figure.');
      transfer=checkedTransfer(binding,sameSource?draft:revision,inputs,numeric,conversion);if(transfer.error)return setError(transfer.error);
    }
    const evidence={...revision,evidence:undefined,history:undefined,original:undefined,kind:revision.status==='sourced'?'record':revision.status==='unverified'?'missing':'user-evidence',recordUrl:verifiedURL(revision.source)||null,recordLocator:revision.recordLocator||revision.source};
    onCommit({...revision,evidence,conversion:transfer?.conversion},binding,transfer?String(transfer.value):numeric);
  }
  return <form className="ec-editor" onSubmit={submit}>
    <div className="ec-grid">{field('value','Value',{required:true})}
      <label className="ec-field"><span>Evidence status</span><select value={draft.status} onChange={e=>update('status',e.target.value)}>{statuses.map(s=><option key={s}>{s}</option>)}</select></label>
      {sources.length>0 && <label className="ec-field ec-wide"><span>Use an opened source</span><select value={sources.some(s=>s.url===draft.source)?draft.source:''} onChange={e=>{const source=sources.find(s=>s.url===e.target.value);if(source)setDraft({...draft,source:source.url,excerpt:source.text||'',checkedAt:stamp(source.checkedAt)||dateOnly()});}}><option value="">Select a source</option>{sources.map((s,j)=><option key={j} value={s.url}>{s.title || s.url}</option>)}</select></label>}
      {field('source','Source URL or quote reference')}{field('checkedAt','Date checked',{type:'date',max:dateOnly()})}
      {field('effectiveDate','Effective or quote date',{type:'date'})}{field('expiry','Valid through',{type:'date'})}
      {field('currency','Currency',{placeholder:'USD, CNY, or N/A'})}{field('unit','Unit',{placeholder:'per piece, shipment, %, …'})}
      {field('recordLocator','Exact record, line, SKU or quote ID')}{field('observationDate','Observation date',{type:'date'})}{field('country','Country / market')}{field('variant','Exact product variant')}{field('quantity','Quantity / tier')}{field('shippingTerms','Shipping terms')}{field('taxTreatment','Tax treatment')}
      <label className="ec-field ec-wide"><span>Supporting excerpt or supplied evidence</span><textarea value={draft.excerpt||''} onChange={e=>update('excerpt',e.target.value)}/></label>
      <label className="ec-field ec-wide"><span>Conditions or method</span><textarea value={draft.conditions||''} onChange={e=>update('conditions',e.target.value)} placeholder="Variant, quantity tier, route, or estimate method"/></label>
      {allowBinding && <label className="ec-field"><span>Use in calculator</span><select value={binding} onChange={e=>setBinding(e.target.value)}><option value="">Report only</option>{bindable.map(key=><option key={key} value={key}>{fieldNames[key]}</option>)}</select></label>}
      {binding && <><label className="ec-field"><span>Numeric amount in the source record</span><input type="number" min="0" step="any" required value={numeric} onChange={e=>setNumeric(e.target.value)}/></label><ConversionFields value={conversion} onChange={setConversion}/></>}
    </div>
    {draft.status==='sourced' && <p className="ec-hint">Your changes to a source value or its terms are saved as user-provided evidence. The original record stays in the revision history.</p>}
    {error && <p className="ec-warning" role="alert">{error}</p>}
    <div className="ec-actions"><button type="submit" className="ec-primary"><Check size={15}/> Apply evidence</button><button type="button" onClick={onCancel}>Cancel</button></div>
  </form>;
}

export function EvidenceMeta({item}) {
  return <div className="ec-metadata">{item.source && <span>Source <SourceRef value={item.source}/></span>}{item.checkedAt && <span>Checked {stamp(item.checkedAt)}</span>}{item.effectiveDate && <span>Effective / quoted {stamp(item.effectiveDate)}</span>}{item.expiry && <span>Valid through {stamp(item.expiry)}</span>}{item.currency && <span>{item.currency}</span>}{item.unit && <span>{item.unit}</span>}{item.conditions && <span>{item.conditions}</span>}{item.excerpt && <blockquote>{item.excerpt}</blockquote>}</div>;
}

function Findings({report,inputs}) {
  const market=report.intent==='trends',budget=report.intent==='budget';
  if(!market && !budget) return null;
  const relevant=market ? /market evidence|launch|trend|demand/i : /retail comparables|sourcing leads|opened pages/i;
  const observations=(report.sections||[]).flatMap((section,g)=>{
    const items=(section.items||[]).map((item,j)=>report.details?.[`${g}.${j}`] || item);
    if(relevant.test(section.title)) return items;
    if(budget && section.title==='Product identity') return items.filter(item=>item.label==='Product' && item.source==='User-supplied text');
    return [];
  })
    .filter(item=>['sourced','user-provided','calculated','estimated'].includes(item.status) && item.source && item.checkedAt);
  // Prioritize product-level evidence over general economic background.
  observations.sort((a,b)=>Number(/household consumption/i.test(a.label))-Number(/household consumption/i.test(b.label)));
  const totals=calculate(inputs), money=value=>currencyText(value,inputs.currency);
  const launch=report.marketFocus==='suppliers';
  const missing=market ? (launch?'Obtain a dated manufacturer announcement for the requested category and market.':'Obtain dated, product-level observations for the same geography, metric and time window.'):'Add a candidate and a dated supplier price at its MOQ, then confirm freight and entry charges.';
  return <section className="ec-panel ec-findings"><h2>{market?'Market findings':'Budget shortlist'}</h2>
    {market ? <p>{launch?'Supplier announcements for the requested market and time window.':'Buyer-demand evidence for the requested destination and period.'}</p> : <p>Working budget {money(totals.budget)}. Cash available after reserve {money(totals.available)}. {totals.minimumGoods!==null?`Goods at the entered MOQ cost ${money(totals.minimumGoods)} (${totals.moq} units × ${currencyText(Number(inputs.unitPrice),inputs.supplierCurrency)} × ${inputs.currency===inputs.supplierCurrency?1:inputs.fx}). `:''}{totals.goodsExceedBudget?'Goods alone exceed the available cash.':'A catalog entry provides a lead. Confirm the matched order and all landed costs before deciding it fits.'}</p>}
    {budget && <div className="ec-proof-links">{[["Cash budget","Budget"],["Cash available","After reserve"],...(totals.minimumGoods!==null?[["Goods at MOQ","MOQ goods"]]:[])].map(([key,label])=><div key={key}><small>{label}</small><FigureEvidence name={key} report={report} direction={report.direction}/></div>)}</div>}{observations.length ? <ul>{observations.slice(0,4).map((item,j)=><li key={j}><strong>{item.label}</strong>{safeURL(item.value)?<SourceRef value={item.value}/>:<p>{String(item.value)}</p>}<span className="ec-status">{item.status}</span><small>Source <SourceRef value={item.source}/> · Checked {stamp(item.checkedAt)}</small><EvidencePanel item={item}/></li>)}</ul> : <p className="ec-hint">{market?'No attributable observation answers this market question yet.':'No named candidate has a confirmed, matched quote in the research results yet.'} {missing}</p>}
  </section>;
}

const freightModes=['Express','Air','Sea','Standard parcel','LCL','FCL','Dropshipping'];
function FreightQuotes({report,direction,onChange}) {
  const [mode,setMode]=useState(''),[form,setForm]=useState({}),[error,setError]=useState('');
  const i=activeInputs(report,direction),quotes=report.freightQuotes || {},route=direction==='US_CN'?'USA → China':'China → USA';
  const open=name=>{setMode(name);setForm({currency:i.currency,route,units:'',size:'',cost:'',delivery:'',scope:'',exclusions:'',date:'',expiry:'',source:'',...quotes[name]});setError('');};
  const money=(v,currency)=>new Intl.NumberFormat('en-US',{style:'currency',currency}).format(v);
  function save(ev) {
    ev.preventDefault();const old=quotes[mode];
    const data=Object.fromEntries(['cost','currency','route','units','size','delivery','scope','exclusions','date','expiry','source'].map(key=>[key,form[key]]));
    Object.assign(data,{status:'user-provided',checkedAt:dateOnly(),history:old?[...(old.history||[]),{...old,history:undefined}]:[]});
    onChange({...report,freightQuotes:{...quotes,[mode]:data}});setMode('');
  }
  function select(name) {
    const quote=quotes[name];
    if (i.includeFreight) {setError('The supplier price already includes freight. Check the supplier terms before selecting a separate transport charge.');return;}
    if ((quote.worksheet && (!quote.completeTransport || quote.direction!==direction)) || !/door[ -]to[ -]door/i.test(quote.scope||'')) {
      setError('This comparison covers part of the route. Use a complete door-to-door freight amount for this shipment in the calculator.');return;
    }
    if(quote.worksheet && i.shippingOrigin && i.shippingOrigin.trim().toLowerCase()!==quote.rules.origin.trim().toLowerCase()) {
      setError('The carrier worksheet and the scenario specify different shipping origins. Match the shipment before applying the rate.');return;
    }
    if (quote.date>dateOnly()) {setError('This quote has a future issue date.');return;}
    if (quote.currency!==i.currency || Number(quote.units)!==Number(i.quantity)) {setError('Match this quote’s currency and shipment quantity to the active calculator scenario first.');return;}
    if (!quote.expiry || quote.expiry<(i.entryDate>dateOnly()?i.entryDate:dateOnly())) {setError('Obtain a quote valid through the intended entry before applying the freight cost.');return;}
    let next=editInput(report,direction,'freight',quote.cost);
    const origin=quote.worksheet?quote.rules.origin:i.shippingOrigin;
    if (quote.worksheet && !i.shippingOrigin) next=editInput(next,direction,'shippingOrigin',origin);
    if (!i.expiry || quote.expiry<i.expiry) next=editInput(next,direction,'expiry',quote.expiry);
    const e=economicsOf(next,direction),nameKey=e.scenario;
    onChange({...next,economics:{...e,evidence:{...e.evidence,[nameKey]:{...e.evidence[nameKey],freight:{value:quote.cost,orderQuantity:Number(quote.units),shipmentQuote:{...Object.fromEntries(['route','units','size','scope','currency','cost','date','expiry','exclusions','source','ruleSignature'].map(key=>[key,quote[key]])),service:name,direction,origin:i.shippingOrigin || origin},status:'user-provided',checkedAt:dateOnly(),effectiveDate:quote.date,expiry:quote.expiry,source:quote.source,currency:quote.currency,unit:'shipment',conditions:`${name}, ${quote.route}, ${quote.units} units, ${quote.size}, ${quote.scope}`}}}}});setError('Quote applied to the active scenario.');
  }
  return <details className="ec-panel"><summary><ArrowUpRight size={17}/>Express, air and sea quotes<ChevronDown size={15}/></summary><p className="ec-hint">Compare shipment quotes for {route}. A partial-leg quote still needs the remaining route costs.</p>
    {onChange&&<FreightWorksheet direction={direction} onSave={(name,quote)=>{const old=quotes[name];
      onChange({...report,freightQuotes:{...quotes,[name]:{...quote,history:old?[...(old.history||[]),{...old,history:undefined}]:[]}}});}}/>}
    {Object.entries(quotes).filter(([,quote])=>quote.worksheet).map(([name,quote])=><details className="ec-ledger" key={name}>
      <summary>{name} · {quote.serviceName} · {quote.completeTransport?'Door-to-door rate':'Partial freight subtotal'}</summary>
      <p>{quote.formula}</p><p>{quote.observations.map(([label,value])=>label+' '+value).join(' · ')}</p>
      <EvidencePanel item={{...quote,kind:'user-evidence',value:quote.cost,recordLocator:quote.source,effectiveDate:quote.date,conditions:quote.exclusions}}>
        <dl>{Object.entries(quote.rules).map(([key,value])=><div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
      </EvidencePanel></details>)}
    {freightModes.map(name=>{const q=quotes[name];return <div className="ec-ledger" key={name}><div className="ec-row-title"><strong>{name}</strong><span>{q?money(q.cost,q.currency):'Quote needed'}</span>{onChange && <button className="ec-icon" aria-label={`Edit ${name.toLowerCase()} shipment quote`} onClick={()=>open(name)}><Pencil size={13}/></button>}</div>{q?<><p>{money(q.cost/q.units,q.currency)} per purchased unit ({money(q.cost,q.currency)} ÷ {q.units}) · {q.delivery} · {q.scope}</p><EvidencePanel item={{...q,kind:'user-evidence',quantity:q.units,recordLocator:q.source,shippingTerms:q.scope,effectiveDate:q.date,conditions:`${q.route}, ${q.size}, ${q.units} units`,unit:'per shipment'}}><p>{money(q.cost,q.currency)} ÷ {q.units} = {money(q.cost/q.units,q.currency)} per purchased unit. Exclusions: {q.exclusions || 'not recorded'}.</p></EvidencePanel>{onChange && <button className="ec-link" onClick={()=>select(name)}>Use {name.toLowerCase()} quote in calculator</button>}</>:<span className="ec-hint">Delivery range, shipment size, service coverage and quote date pending.</span>}</div>;})}
    {mode && <form className="ec-editor" onSubmit={save}><h4>{mode} shipment quote</h4><div className="ec-grid">{[['cost','Shipment cost','number'],['units','Purchased units in shipment','number'],['size','Shipment weight and dimensions'],['route','Full route'],['delivery','Delivery range'],['scope','Door-to-door or covered legs'],['exclusions','Quote exclusions or surcharges'],['date','Quote date','date'],['expiry','Valid through','date'],['source','Carrier or forwarder quote reference']].map(([key,label,type])=><label className="ec-field" key={key}><span>{label}</span><input type={type||'text'} required={key!=='exclusions'} min={type==='number'?(key==='units'?1:0):key==='expiry'?form.date:undefined} max={key==='date'?dateOnly():undefined} step={key==='cost'?'any':undefined} value={form[key]||''} onChange={ev=>setForm({...form,[key]:ev.target.value})}/></label>)}<label className="ec-field"><span>Quote currency</span><select value={form.currency} onChange={ev=>setForm({...form,currency:ev.target.value})}><option>USD</option><option>CNY</option></select></label></div><div className="ec-actions"><button className="ec-primary" type="submit">Save shipment quote</button><button type="button" onClick={()=>setMode('')}>Cancel</button></div></form>}{error&&<p role="status" className="ec-hint">{error}</p>}</details>;
}

const emptySections = [
  ['Product identity',['Identity and description','Variations and materials','Main uses','Unresolved specifications']],
  ['Sourcing',['Supplier options and legal identity','Supplier base price and currency','Quantity tier and MOQ','Sample price','Quoted shipping terms']],
  ['Destination comparables',['Comparable variant, pack and condition','Channel and shipping terms','Asking price','Completed sales']],
  ['Classification and entry',['Country of manufacture','Shipping origin','Intended entry date','Candidate HS and destination code','Classification rationale and unresolved specifications','Base duty and additional tariffs','Import taxes and customs fees','Effective dates and ruling needed']],
  ['Shipping options',['Express quote','Air quote','Sea quote']],['Destination demand',['Geography and time window','Demand measure and direction','Competition','Seasonality','Verified launch date']],
  ['Compliance and supplier checks',['Certifications and restrictions','Trademark and patent checks','Supplier registry identity','Quote, bank beneficiary and supporting documents']],
].map(([title,labels])=>({title,items:labels.map(label=>({label,value:'Verification needed',status:'unverified'}))}));

function exportReport(report,decision) {
  const file=new Blob([JSON.stringify({...report,brand:'AI/SSISTLY',decision},null,2)],{type:'application/json'}), url=URL.createObjectURL(file);
  const a=document.createElement('a'); a.href=url; a.download=`AISSISTLY-${(report.title||'report').replace(/[^\p{L}\p{N}-]+/gu,'-').slice(0,64)}-${dateOnly()}.json`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}

export default function Report({report,direction='CN_US',onChange,onSave,onRefresh,onCalculator,onEstimate,busy}) {
  const [editing,setEditing]=useState('');
  if (!report) return <div className="ec-empty"><FileSearch/><h2>Product report</h2><p>Research a product in Chat to open its report.</p></div>;
  if (report.productReports) return <article className="ec-page ec-report">
    <header className="ec-head"><div><div className="ec-imprint">AI/SSISTLY <span>Product report</span></div><h1>{report.title}</h1></div>
      <div className="ec-actions">{onSave && <button className="ec-primary" onClick={()=>onSave(report)}><Save size={16}/>Save report</button>}
        {onRefresh && <button disabled={busy} onClick={()=>onRefresh(report)}><RefreshCw size={15}/>Refresh research</button>}</div>
    </header>
    <ProductComparison reports={report.productReports}/>
  </article>;
  const legacyCategory = legacyCategoryPlaceholder(report);
  if (report.categoryShortlist || legacyCategory) return <article className="ec-page ec-report">
    <div className="ec-imprint">AI/SSISTLY <span>Product shortlist</span></div>
    {report.categoryShortlist ? <ProductShortlist report={report} onEstimate={onEstimate} busy={busy} standalone/> :
      <><h1>{legacyCategory}</h1><p>Recheck sources for product options in this category.</p></>}
    {onRefresh && <div className="ec-actions product-shortlist-refresh"><button disabled={busy} onClick={()=>onRefresh(report)}><RefreshCw size={15}/>Recheck sources</button></div>}
  </article>;
  const econ=economicsOf(report,direction), inputs=activeInputs(report,direction), decision=assess(report,direction);
  const overview=selectedProductOverview(report);
  if (overview && report.productQueryScope) return <article className="ec-page ec-report">
    <header className="ec-head"><div><div className="ec-imprint">AI/SSISTLY <span>Product report</span></div><h1>{overview.name}</h1></div>
      <div className="ec-actions">{onSave && <button className="ec-primary" onClick={()=>onSave(report)}><Save size={16}/>Save report</button>}
        {onRefresh && <button disabled={busy} onClick={()=>onRefresh(report)}><RefreshCw size={15}/>Refresh research</button>}</div>
    </header>
    <MarketplacePriceLookup search={report.priceSearch} report={report}>
    <MarketplacePrices/>
    <ProductDataTable report={report}/>
    </MarketplacePriceLookup>
    <CompetitorAnalysis analysis={report.competitorAnalysis} product={overview.name} expanded={report.competitorAnalysis?.sellerCount > 0}
      attempts={report.productEvidence?.attempts}/>
    {report.productQueryScope.metric === 'completed' && <ReferenceChecks report={report} onChange={onChange}/>}
  </article>;
  const hasImportDecision=Boolean(overview && report.importDecision && !report.economics);
  const results=calculate(inputs);
  const sections=report.sections?.length?report.sections:emptySections, sources=report.sources || [];
  function apply(key,original,draft,binding,numeric) {
    let next={...report,details:{...report.details,[key]:{...draft,original:original.original || original,history:[...(original.history||[]),{...original,history:undefined,original:undefined}]}}};
    const identityField={'Country of manufacture':'manufacture','Shipping origin':'shippingOrigin','Intended entry date':'entryDate'}[original.label];
    if(identityField && ['sourced','user-provided'].includes(draft.status) && (identityField!=='entryDate'||/^\d{4}-\d\d-\d\d$/.test(draft.value))) {
      next=editInput(next,direction,identityField,draft.value);
      const e=economicsOf(next,direction);
      next.economics={...e,evidence:{...e.evidence,[e.scenario]:{...e.evidence[e.scenario],[identityField]:draft}}};
    }
    if (binding) {
      next=editInput(next,direction,binding,numeric);
      if (draft.expiry && (!inputs.expiry || draft.expiry<inputs.expiry)) next=editInput(next,direction,'expiry',draft.expiry);
      const e=economicsOf(next,direction);
      next.economics={...e,evidence:{...e.evidence,[e.scenario]:{...e.evidence[e.scenario],[binding]:{...draft}}}};
    }
    onChange?.(next);setEditing('');
  }
  return <article className="ec-page ec-report">
    <header className="ec-head"><div><div className="ec-imprint">AI/SSISTLY <span>Product report</span></div><h1>{overview?.name || report.title || 'Product report'}</h1>{overview ? <>{overview.assessment && <p>{overview.assessment}</p>}<ProductSourceLink overview={overview}/></> : <p>{report.description || 'Trade research and order economics'}</p>}</div>
      <div className="ec-actions">{onSave && <button className="ec-primary" onClick={()=>onSave(report)}><Save size={16}/>Save report</button>}{onRefresh && <button onClick={()=>onRefresh(report)}><RefreshCw size={15}/>Refresh research</button>}<button aria-label="Download report JSON" title="Download report JSON" onClick={()=>exportReport(report,decision)}><Download size={16}/></button></div></header>
    <div className="ec-report-meta"><span>{direction==='US_CN'?'USA → China':'China → USA'}</span>{report.checkedAt && <span>Research checked {stamp(report.checkedAt)}</span>}{econ.testData && <strong>Test data</strong>}{(report.savedDecision?.verdict || report.savedVerdict) && <span>Saved verdict {report.savedDecision?.verdict || report.savedVerdict}{report.savedAt?` on ${stamp(report.savedAt)}`:''}</span>}</div>
    <MarketplacePriceLookup search={report.priceSearch} report={report}>
    <MarketplacePrices/>
    {hasImportDecision && <ImportDecision report={report} standalone/>}
    {overview && <ProductDataTable report={report}/>}
    </MarketplacePriceLookup>
    <CompetitorAnalysis analysis={report.competitorAnalysis} product={overview?.name} expanded={report.competitorRequested || report.competitorAnalysis?.sellerCount > 0}
      attempts={report.productEvidence?.attempts} busy={busy}/>
    {report.websiteScan && <section className="ec-panel"><h2>{report.websiteScan.language==='zh'?'网站商品分析':'Website findings'}</h2><p style={{whiteSpace:'pre-line'}}>{report.answer}</p><WebsiteEvidence report={report} coverageOnly/></section>}
    {report.chinaTrend && <section className="ec-panel"><h2>Product ranking</h2><p style={{whiteSpace:'pre-line'}}>{report.answer}</p></section>}
    <SourceQuality report={report}/>
    {report.marketplace && report.answer && <section className="ec-panel marketplace-findings"><h2>{report.marketplace.language==='zh'?'市场研究结果':'Marketplace findings'}</h2><p style={{whiteSpace:'pre-line'}}>{report.answer}</p></section>}
    {!hasImportDecision && <section className="ec-decision"><div className="ec-decision-title"><ShieldCheck size={20}/><span>Decision summary</span></div><h2>{decision.verdict}</h2><p>{decision.reason}</p><dl><div><dt>Biggest risk</dt><dd>{decision.risk}</dd></div><div><dt>Next fact to verify</dt><dd>{decision.next}</dd></div></dl></section>}
    {results.maxFreight!==null && <section className="ec-panel"><h3>Maximum freight at target margin</h3><p>{results.maxFreight<0?'The target margin is missed even with zero freight.':`${currencyText(results.maxFreight,inputs.currency)} per shipment at a ${results.target}% target margin.`}</p><FigureEvidence name="Maximum freight at target margin" report={report} direction={direction}/></section>}
    <Conflicts report={report} direction={direction} onChange={onChange}/>
    <Findings report={report} inputs={inputs}/>
    <OfferComparison comparison={report.offerComparison} hideAutomatic={Boolean(report.competitorAnalysis?.currencyGroups?.length)}/>
    <PlatformCoverage entries={report.platformCoverage}/>
    <SupplierRequest report={report}/>
    <Opportunity report={report} economics={econ} results={results} onChange={onChange}/>
    {(report.warnings||[]).length>0 && <details className="ec-panel"><summary><FileSearch size={16}/>Research limitations<ChevronDown size={15}/></summary><ul>{report.warnings.map((w,j)=><li key={j}>{w}</li>)}</ul></details>}
    {(report.clarifications||[]).length>0 && <section className="ec-panel"><h3>Details to clarify</h3><ul>{report.clarifications.map((w,j)=><li key={j}>{w}</li>)}</ul></section>}
    <div className="ec-section-head"><h2>Research evidence</h2>{onCalculator && <button className="ec-link" onClick={()=>onCalculator(report)}><CalculatorIcon size={16}/>Edit costs <ArrowUpRight size={13}/></button>}</div>
    <ReferenceChecks report={report} onChange={onChange}/>
    {sections.map((group,g)=><details className="ec-panel ec-report-group" key={`${group.title}-${g}`} open={g===0 || undefined}><summary><BookOpen size={17}/>{group.title}<ChevronDown size={15}/></summary>
      {(group.items||[]).map((item,j)=>{const key=`${g}.${j}`,current=report.details?.[key]||item;return <div className="ec-report-row" key={key}><div className="ec-row-title"><strong>{current.label}</strong><span className="ec-status">{current.status || 'unverified'}</span>{onChange && <button className="ec-icon" title={`Edit ${current.label}`} aria-label={`Edit ${current.label}`} onClick={()=>setEditing(editing===key?'':key)}><Pencil size={13}/></button>}</div><p>{String(current.value??'Verification needed')}</p><EvidencePanel item={current}/>{current.original && <details className="ec-original"><summary>Original evidence</summary><p>{String(current.original.value ?? 'Unverified')} · {current.original.status}</p><EvidenceRecord item={current.original}/></details>}
        {editing===key && <EvidenceEditor original={current} sources={sources} directory={report.referenceChecks||[]} allowBinding inputs={inputs} onCommit={(...args)=>apply(key,current,...args)} onCancel={()=>setEditing('')}/>}</div>;})}</details>)}
    <FreightQuotes report={report} direction={direction} onChange={onChange}/>
    <details className="ec-panel"><summary><ClipboardCheck size={17}/>Checks completed by you<ChevronDown size={15}/></summary><p className="ec-hint">Record the document, result, and any limits for each completed check. Leave unresolved checks blank. The decision uses these user-provided records.</p><div className="ec-grid">{verificationChecks.map(([key,label])=>{
      const checks=(econ.scenario==='Base' ? econ.checks : econ.scenarioChecks?.[econ.scenario] || econ.checks);
      const record=checks[key] || {};
      function recordReview(change) {
        const updated={...checks,[key]:{...record,outcome:'unconfirmed',...change,checkedAt:dateOnly(),reviewRequired:false,status:'user-provided'}};
        onChange?.({...report,economics:{...econ,checks:econ.scenario==='Base'?updated:econ.checks,scenarioChecks:{...econ.scenarioChecks,[econ.scenario]:updated}}});
      }
      return <div className="ec-review" key={key}><h4>{label}</h4>
        <label className="ec-field"><span>Exact document, capture or quote reference</span><input value={record.reference||''} onChange={ev=>recordReview({reference:ev.target.value})}/></label>
        <label className="ec-field"><span>Product-specific result and scope</span><textarea value={record.finding||''} onChange={ev=>recordReview({finding:ev.target.value})}/></label>
        <label className="ec-check"><input type="checkbox" checked={record.outcome==='confirmed' && !record.reviewRequired} disabled={!record.reference?.trim()||!record.finding?.trim()} onChange={ev=>recordReview({outcome:ev.target.checked?'confirmed':'unconfirmed'})}/>I verified this result for the proposed order.</label>
        {record.reviewRequired && <small>An input changed after this check.</small>}</div>;
    })}</div></details>
    <details className="ec-panel"><summary><ExternalLink size={17}/>Opened sources ({sources.length})<ChevronDown size={15}/></summary>{sources.length?sources.map((source,j)=><div className="ec-source" key={j}><strong>{source.title}</strong><SourceRef value={source.url}/><small>Checked {stamp(source.checkedAt)||'date unavailable'}</small><p>{source.text}</p></div>):<p className="ec-hint">No underlying page was confirmed for this report. Add dated quotes or opened source evidence to the relevant field.</p>}</details>
  </article>;
}
