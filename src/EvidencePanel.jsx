import React from 'react';
import {ExternalLink} from 'lucide-react';
import {evidenceDimensions} from './referenceEvidence';

const chinaClock=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
export function chinaCheckTime(value) {
  const timestamp=Date.parse(value);
  return Number.isFinite(timestamp)?chinaClock.format(timestamp)+' China time':'Time unconfirmed';
}

export function verifiedURL(value) {
  try {const url=new URL(value);return ['https:','http:'].includes(url.protocol)?url.href:'';} catch {return '';}
}
export function DocumentLink({value,label}) {
  const target=verifiedURL(value);
  return target?<a href={target} target="_blank" rel="noreferrer">{label || new URL(target).hostname} <ExternalLink size={11}/></a>:<span>{value||'Not supplied'}</span>;
}

export function EvidenceRecord({item={},context={}}) {
  const evidence={...item,...(item.evidence || {})};
  const guidance=evidence.kind==='directory';
  const source=evidence.exactUrl || evidence.recordUrl || evidence.evidenceUrl || evidence.recordLocator || (!guidance && (evidence.url||evidence.sourceUrl||evidence.source));
  const sourceText=typeof source==='string'?source:source?.url || source?.name;
  const sourceKind=evidence.recordType || evidence.sourceKind || ({record:'Exact source record','user-evidence':'User-supplied evidence',calculation:'Calculation',directory:'Directory / general guidance',missing:'Missing evidence'})[evidence.kind] || (item.status==='user-provided'?'User-supplied evidence':item.status==='calculated'?'Calculation':item.status==='estimated'?'Estimate':'Unverified source scope');
  const quality=evidence.quality || item.quality;
  const publisher=item.sourceName || evidence.sourceName || quality?.publisher;
  const dimensionValues={...context,...evidence,...(evidence.dimensions||{}),variant:evidence.variant||evidence.productVariant||evidence.dimensions?.variant||context.variant,effectiveDate:evidence.effectiveDate||context.effectiveDate};
  return <div className="ec-evidence-record">
    {quality && <div className="source-check">
      <strong>{quality.label}</strong>{quality.detail&&<p>{quality.detail}</p>}
      <dl>{Object.entries({Publisher:quality.publisher||quality.publisherHost,'Checked at':quality.checkedAt,
        'Publisher’s publication date':quality.publicationDate,'Page modification date':quality.pageModifiedDate,
        'Observation date or period':quality.observationDate||quality.period,'Effective date':quality.effectiveDate,
        'Valid from':quality.validFrom,'Valid through':quality.validUntil}).filter(([,value])=>value).map(([label,value])=>
          <React.Fragment key={label}><dt>{label}</dt><dd>{String(value)}</dd></React.Fragment>)}</dl>
    </div>}
    <dl><dt>Evidence type</dt><dd>{sourceKind}</dd><dt>Status</dt><dd>{item.status || evidence.status || 'Unverified'}</dd>
    <dt>Observed value</dt><dd>{String(item.observedValue??evidence.value??'').trim()||'Not specified'}</dd>
    <dt>Source</dt><dd>{publisher || (typeof evidence.source==='string'&&!verifiedURL(evidence.source)?evidence.source:'See record or guidance link')}</dd>
    <dt>Exact record</dt><dd><DocumentLink value={sourceText}/></dd>
    {verifiedURL(evidence.listingUrl) && <><dt>Public listing</dt><dd><DocumentLink value={evidence.listingUrl} label="Open listing"/></dd></>}
    {evidence.recordLocator && <><dt>Record locator</dt><dd>{evidence.recordLocator}</dd></>}
    {evidence.marketRecordLocator && <><dt>Retail market evidence</dt><dd>{evidence.marketRecordLocator}{evidence.marketRecordUrl && evidence.marketRecordUrl !== source && <> · <DocumentLink value={evidence.marketRecordUrl}/></>}</dd></>}
    {(evidence.guidanceUrl||guidance) && <><dt>General guidance</dt><dd><DocumentLink value={evidence.guidanceUrl||evidence.source||evidence.url}/></dd></>}
    <dt>Date checked</dt><dd>{item.chartTiming?chinaCheckTime(evidence.checkedAt):String(evidence.checkedAt || '').slice(0,10) || 'Not recorded'}</dd>
    {Object.entries({...evidenceDimensions,publicationDate:'Publication date',observationDate:'Observation date',packSize:'Pack size',condition:'Product condition',shippingTerms:'Shipping terms',taxTreatment:'Tax treatment'}).map(([key,label])=><React.Fragment key={key}><dt>{label}</dt><dd>{String(dimensionValues[key]??'').trim() || 'Not specified'}</dd></React.Fragment>)}</dl>
    {(evidence.excerpt||evidence.text||evidence.finding) && <blockquote>{evidence.excerpt || evidence.text || evidence.finding}</blockquote>}
    {evidence.formula && <p>{String(evidence.formula)}</p>}
    {Array.isArray(item.calculationInputs) && item.calculationInputs.length > 0 && <ul>
      {item.calculationInputs.map((input,index)=><li key={index}><details>
        <summary>{input.label} · {input.value}</summary>
        <EvidenceRecord item={input}/>
      </details></li>)}
    </ul>}
    {item.conversion && <p>Documented conversion · {item.conversion.formula}. {item.conversion.reason} · {item.conversion.source} · {item.conversion.date}</p>}
  </div>;
}

export function ConversionFields({value={},onChange}) {
  const defaults={enabled:false,numerator:'1',denominator:'',fx:'',...value};
  function set(key,v){onChange({...defaults,[key]:v});}
  return <div className="ec-wide"><label className="ec-check"><input type="checkbox" checked={!!value.enabled} onChange={e=>set('enabled',e.target.checked)}/>Apply a documented currency or unit conversion</label>
    {value.enabled && <><p className="ec-hint">Converted amount = source amount × currency rate × multiplier ÷ units covered. For a price per box, enter the verified number of items per box. The same currency uses a rate of 1.</p>
      <div className="ec-grid">{[['fx','Target currency per source currency','number'],['numerator','Quantity multiplier','number'],['denominator','Units covered by the quote','number'],['source','Conversion record or rate source','text'],['date','Conversion observation date','date'],['reason','Conversion basis and applicable terms','text']].map(([key,label,type])=><label className="ec-field" key={key}><span>{label}</span><input type={type} step={type==='number'?'any':undefined} value={defaults[key]||''} onChange={e=>set(key,e.target.value)}/></label>)}</div></>}
  </div>;
}

export function EvidencePanel({item,context,children,label='View evidence',ariaLabel}) {
  const [open,setOpen]=React.useState(false);
  return <details className="ec-evidence-panel" onToggle={e=>setOpen(e.currentTarget.open)}><summary aria-label={ariaLabel}>{label}</summary>{open && item && <EvidenceRecord item={item} context={context}/>} {open && children}</details>;
}
