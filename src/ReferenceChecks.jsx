import React,{useState} from 'react';
import {BookOpen,ChevronDown,FileCheck2,Scale} from 'lucide-react';
import {activeInputs,editInput,economicsOf,fieldNames} from './economics';
import {ConversionFields,DocumentLink,EvidencePanel,verifiedURL} from './EvidencePanel';
import {checkedTransfer,evidenceDimensions,recordSignature,reportConflicts,topicDetails,topicKeyFor} from './referenceEvidence';

const today=()=>new Date().toLocaleDateString('sv-SE');
const captureTypes=['Opened exact record','Authorized export','Pasted record','Screenshot','Dated quote'];
const bindings=['unitPrice','freight','insurance','dutyRate','additionalRate','taxRate','fees','fulfillment','sellingPrice','sellingFee','fx','moq'];
const amountKeys=new Set(['unitPrice','freight','insurance','fees','fulfillment','sellingPrice']);

function copyEvidence(item){return {...item,kind:'user-evidence',recordUrl:verifiedURL(item.recordLocator)||null,source:item.sourceName,excerpt:item.finding};}
function newId(){return globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random().toString(36).slice(2)}`;}

function ManualRecord({check,previous,report,onSave,onCancel}) {
  const topicKey=topicKeyFor(check),fields=topicDetails[topicKey]?.fields||{};
  const [draft,setDraft]=useState(()=>({...previous,product:previous?.product || report.title || '',checkedAt:today(),recordType:previous?.recordType||captureTypes[0],outcome:previous?.outcome||'Unresolved',facts:{...previous?.facts}}));
  const [error,setError]=useState(''),[reading,setReading]=useState(false);
  const set=(key,value)=>setDraft(d=>({...d,[key]:value}));
  const control=(key,label,type='text',required=false)=><label className="ec-field" key={key}><span>{label}</span><input type={type} required={required} max={key==='checkedAt'?today():undefined} value={draft[key]??''} onChange={e=>set(key,e.target.value)}/></label>;
  async function capture(file) {
    if(!file)return;
    const used=Object.values(report.referenceFiles||{}).reduce((n,r)=>n+(r.size||0),0);
    if(file.size>1024**2 || used+file.size>3*1024**2)return setError('Saved captures allow 1 MiB per file and 3 MiB per report. Paste the relevant excerpt or use a smaller authorized export.');
    if(!/\.(png|jpe?g|webp|pdf|txt|csv|tsv|json|xlsx)$/i.test(file.name))return setError('Use an image, PDF, text, CSV, TSV, JSON or XLSX file.');
    setReading(true);setError('');
    try{const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error('The capture could not be read.'));reader.readAsDataURL(file);});
      setDraft(current=>({...current,recordLocator:current.recordLocator||file.name,attachment:{id:newId(),name:file.name,size:file.size,type:file.type,data}}));
    }catch(err){setError(err.message);}finally{setReading(false);}
  }
  function save(e) {
    e.preventDefault();
    if(!draft.finding?.trim() || !draft.recordLocator?.trim() || !draft.product?.trim())return setError('Record the product, exact document reference, and what it shows.');
    if(draft.outcome==='Matched' && (draft.recordLocator.trim()===check.url || verifiedURL(draft.finding) || !draft.variant?.trim() || !draft.country?.trim() || !Object.values(draft.facts).some(v=>v.trim()))) return setError('A matched finding needs a product-specific record or export, market, variant, and a completed topic detail.');
    if(draft.metric && (draft.value==null || String(draft.value).trim()==='' || !Number.isFinite(Number(draft.value)) || Number(draft.value)<0 || !draft.unit?.trim() || amountKeys.has(draft.metric)&&!draft.currency?.trim())) return setError('For a comparable figure, supply a nonnegative value, unit, and monetary currency when applicable.');
    onSave({...draft,id:newId(),replaces:previous?.id||null,sourceId:check.id,topicKey,sourceName:check.sourceName,direction:report.direction,status:'user-provided',originalCheck:{id:check.id,status:check.status,url:check.url,reason:check.reason,checkedAt:check.checkedAt||null},recordedAt:new Date().toISOString()});
  }
  return <form className="ec-editor" onSubmit={save}><h4>{previous?'Amend finding':'Record product-specific evidence'}</h4><div className="ec-grid">
    {control('product','Product / model','text',true)}{control('variant','Exact variant or model identifier')}{control('country','Country or market')}
    <label className="ec-field"><span>Evidence format</span><select value={draft.recordType} onChange={e=>set('recordType',e.target.value)}>{captureTypes.map(s=><option key={s}>{s}</option>)}</select></label>
    <label className="ec-field"><span>Attach authorized export, screenshot or quote</span><input type="file" accept=".png,.jpg,.jpeg,.webp,.pdf,.txt,.csv,.tsv,.json,.xlsx" onChange={e=>capture(e.target.files?.[0])}/>{draft.attachment&&<small>Saved copy · {draft.attachment.name}</small>}</label>
    {control('recordLocator','Exact document URL, export, capture or quote reference','text',true)}{control('checkedAt','Date checked','date',true)}{control('effectiveDate','Effective or quote date','date')}{control('observationDate','Observation date','date')}
    {Object.entries(fields).map(([key,label])=><label className="ec-field" key={key}><span>{label}</span><input value={draft.facts[key]||''} onChange={e=>set('facts',{...draft.facts,[key]:e.target.value})}/></label>)}
    <label className="ec-field"><span>Finding outcome</span><select value={draft.outcome} onChange={e=>set('outcome',e.target.value)}>{['Unresolved','Matched','Adverse'].map(s=><option key={s}>{s}</option>)}</select></label>
    <label className="ec-field ec-wide"><span>Finding and supporting excerpt</span><textarea required value={draft.finding||''} onChange={e=>set('finding',e.target.value)}/></label>
    <label className="ec-field"><span>Comparable figure</span><select value={draft.metric||''} onChange={e=>set('metric',e.target.value)}><option value="">No numeric comparison</option>{bindings.map(k=><option key={k} value={k}>{fieldNames[k]}</option>)}</select></label>
    {draft.metric && <>{control('value','Observed numeric value','number',true)}{['currency','unit','quantity','channel','period','conditions'].map(k=>control(k,evidenceDimensions[k]))}{control('shippingTerms','Shipping terms')}{control('taxTreatment','Tax treatment')}</>}
    </div>{error && <p role="alert" className="ec-warning">{error}</p>}<div className="ec-actions"><button type="submit" disabled={reading} className="ec-primary">Record finding</button><button type="button" onClick={onCancel}>Cancel</button></div></form>;
}

export function ReferenceChecks({report,onChange}) {
  const [editing,setEditing]=useState(null);
  const original=report.referenceChecks || [], saved=Object.values(report.referenceEvidence||{}).flat().filter(Boolean);
  const rows=[...original];
  for(const rec of saved) if(!rows.some(r=>r.id===rec.sourceId))rows.push({...rec.originalCheck,id:rec.sourceId,sourceName:rec.sourceName,topicKey:rec.topicKey,topic:'Earlier product-specific evidence'});
  const topics=[...new Set(rows.map(r=>r.topic))];
  function save(item){
    const files={...report.referenceFiles},attachment=item.attachment;
    if(attachment?.data){files[attachment.id]=attachment;item={...item,attachment:{id:attachment.id,name:attachment.name,size:attachment.size,type:attachment.type}};}
    onChange({...report,referenceFiles:files,referenceEvidence:{...report.referenceEvidence,[item.sourceId]:[...(report.referenceEvidence?.[item.sourceId]||[]),item]}});setEditing(null);
  }
  return <details className="ec-panel ec-references"><summary><BookOpen size={17}/>Research checks and references<ChevronDown size={15}/></summary>
    <p className="ec-hint">A directory link or an opened guide identifies where to look. Record the exact listing, query result, ruling or quote before relying on a product-specific figure.</p>
    {!rows.length && <p>Refresh this report to check the relevant research sources.</p>}
    {topics.map(topic=><section key={topic}><h4>{topic}</h4>{rows.filter(row=>row.topic===topic).map(check=>{
      const records=report.referenceEvidence?.[check.id]||[];
      return <details className="ec-reference-row" key={check.id}><summary><span>{check.sourceName}</span><small>{check.status}</small></summary>
        <p>{check.reason}</p><p><DocumentLink value={check.url} label="Directory / guidance"/>{check.checkedAt&&` · Checked ${String(check.checkedAt).slice(0,10)}`}</p>
        {check.evidenceUrl&&<p><DocumentLink value={check.evidenceUrl} label="Opened record"/></p>}{check.evidenceText&&<blockquote>{check.evidenceText}</blockquote>}
        {check.checks?.length>0 && <ul>{check.checks.map((value,index)=><li key={index}>{value}</li>)}</ul>}
        {records.map(record=><div key={record.id} className="ec-reference-note"><strong>{record.outcome} · {record.recordType}</strong><p>{record.finding}</p><small>User-provided · {record.checkedAt}{records.some(x=>x.replaces===record.id)?' · Earlier version':''}</small><EvidencePanel item={copyEvidence(record)}><dl>{Object.entries(record.facts||{}).map(([k,v])=>v?<React.Fragment key={k}><dt>{topicDetails[record.topicKey]?.fields[k]||k}</dt><dd>{v}</dd></React.Fragment>:null)}</dl></EvidencePanel>
          {report.referenceFiles?.[record.attachment?.id]?.data?.startsWith('data:')&&<a download={record.attachment.name} href={report.referenceFiles[record.attachment.id].data}>Download saved capture · {record.attachment.name}</a>}{onChange&&!records.some(x=>x.replaces===record.id)&&<button className="ec-link" onClick={()=>setEditing({source:check.id,record})}>Amend finding</button>}</div>)}
        {editing?.source===check.id ? <ManualRecord check={check} previous={editing.record} report={report} onSave={save} onCancel={()=>setEditing(null)}/> : onChange && <button className="ec-link" onClick={()=>setEditing({source:check.id})}>Add product-specific evidence</button>}
      </details>;})}</section>)}
  </details>;
}

const definition=k=>evidenceDimensions[k]||k;
export function Conflicts({report,direction,onChange}) {
  const conflicts=reportConflicts(report), inputs=activeInputs(report,direction);
  const [draft,setDraft]=useState({}),[error,setError]=useState('');
  function resolve(conflict) {
    const chosen=conflict.records[Number(draft.index)];
    if(draft.index==null || draft.index==='' || !chosen || !draft.reason?.trim() || !draft.matched) return setError('Select the applicable record, verify its scope, and explain your choice.');
    if(['missing','directory'].includes(chosen.kind) || chosen.outcome==='Adverse' || chosen.outcome==='Unresolved')return setError('An unresolved finding or directory cannot supply an applicable figure.');
    const field=bindings.includes(conflict.metric)?conflict.metric:null;
    const transfer=field?checkedTransfer(field,chosen,inputs,draft.amount,draft.conversion):{};
    if(transfer.error)return setError(transfer.error);
    const value=field?String(transfer.value):undefined;
    let next=field?editInput(report,direction,field,value):{...report};
    if(field){const e=economicsOf(next,direction), name=e.scenario;next.economics={...e,evidence:{...e.evidence,[name]:{...e.evidence[name],[field]:{...chosen,conversion:transfer.conversion,resolutionId:conflict.id,status:'user-provided',source:chosen.recordLocator||chosen.recordUrl||chosen.source,checkedAt:today(),conditions:draft.reason}}}};}
    const before=next.evidenceResolutions?.[conflict.id];
    next.evidenceResolutions={...next.evidenceResolutions,[conflict.id]:{reason:draft.reason,checkedAt:today(),record:chosen,value,conversion:transfer.conversion,records:conflict.records,signature:recordSignature(conflict.records),direction,history:before?[...(before.history||[]),{...before,history:undefined}]:[]}};
    onChange(next);setDraft({});setError('');
  }
  if(!conflicts.length)return null;
  return <details className="ec-panel" open><summary><Scale size={17}/>Evidence differences<ChevronDown size={15}/></summary>{conflicts.map(c=><div className="ec-ledger" key={c.id}><strong>{c.label||fieldNames[c.metric]||c.metric} · {c.status}</strong><p>{c.reason || (c.status==='Different scope'?'The records describe different conditions. Match the intended order before applying a value.':'The figures disagree. Select and document the applicable record before relying on this cost.')}</p>
    {c.differences?.length>0&&<ul>{c.differences.map((d,index)=><li key={index}>{typeof d==='string'?`${definition(d)}: ${c.records.map(record=>record[d]||'unspecified').join(' / ')}`:`${d.label||definition(d.field)}: ${(d.values||[]).join(' / ')}`}</li>)}</ul>}
    {c.records.map((r,j)=><EvidencePanel key={j} label={`View evidence · ${r.value??'record'} · ${j+1}`} item={r}/>)}
    {c.resolution?<p>User selection · {c.resolution.reason} · {c.resolution.checkedAt}</p>:onChange && (draft.id===c.id?<div className="ec-editor"><label className="ec-field"><span>Applicable record</span><select value={draft.index??''} onChange={ev=>setDraft({...draft,index:ev.target.value,amount:'',conversion:{}})}><option value="">Select a record</option>{c.records.map((r,j)=><option key={j} value={j}>{j+1} · {r.value} · {r.recordLocator||r.sourceName||r.source||'Evidence'}</option>)}</select></label>{bindings.includes(c.metric)&&<label className="ec-field"><span>Numeric amount in the source record</span><input type="number" min="0" step="any" value={draft.amount||''} onChange={ev=>setDraft({...draft,amount:ev.target.value})}/></label>}{bindings.includes(c.metric)&&<ConversionFields value={draft.conversion} onChange={v=>setDraft({...draft,conversion:v})}/>}<label className="ec-field"><span>Why this record applies</span><textarea value={draft.reason||''} onChange={ev=>setDraft({...draft,reason:ev.target.value})}/></label><label className="ec-check"><input type="checkbox" checked={!!draft.matched} onChange={ev=>setDraft({...draft,matched:ev.target.checked})}/>I checked the variant, quantity, market, dates, currency and terms.</label>{error&&<p className="ec-warning">{error}</p>}<div className="ec-actions"><button onClick={()=>resolve(c)}>Apply selected record</button><button onClick={()=>setDraft({})}>Cancel</button></div></div>:<button className="ec-link" onClick={()=>{setDraft({id:c.id});setError('');}}>Select applicable evidence</button>)}
  </div>)}</details>;
}
