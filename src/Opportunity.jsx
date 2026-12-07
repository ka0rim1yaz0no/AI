import React from 'react'
import {ClipboardCheck,ChevronDown} from 'lucide-react'
import {opportunityScore} from './opportunityScoring'
import {validDay} from './economicsRules'
import {hasDocumentedReview} from './referenceEvidence'
import {verificationChecks} from './economics'

export default function Opportunity({report,economics,results,onChange}) {
  const scenario=economics.scenario||'Base'
  const settings=report.opportunity?.[scenario]||{}
  const asOf=new Date().toLocaleDateString('sv-SE')
  const checks=scenario==='Base'?economics.checks:economics.scenarioChecks?.[scenario]
  const reviewed=verificationChecks.filter(([k])=>{
    const review=checks?.[k], day=typeof review?.checkedAt==='string'?review.checkedAt.slice(0,10):''
    return validDay(day) && day<=asOf && hasDocumentedReview(review,report.referenceChecks)
  }).length
  const {rows,coverage,score}=opportunityScore(settings,results,reviewed,asOf)
  function edit(key,changes) {
    onChange?.({...report,opportunity:{...report.opportunity,[scenario]:{...settings,[key]:{...settings[key],...changes}}}})
  }
  return <details className="ec-panel"><summary><ClipboardCheck size={17}/>Opportunity score · {score==null?'incomplete':score+' / 100'}<ChevronDown size={15}/></summary>
    <p>{scenario} scenario · {coverage}% of scoring weight has support. Higher scores indicate better suitability for this order.</p>
    {rows.map(({key,label,weight,score:value,points,reason,isModel})=><details className="ec-reference-row" key={key}><summary>{label}
      <small>{value==null?'Evidence needed':value+' / 100'} · {points==null?'—':Number(points.toFixed(2))} points</small></summary>
      {reason && <p>{reason}</p>}<div className="ec-grid">
        <label className="ec-field">Weight<input aria-label={label+' weight'} type="number" min="0" max="100" value={settings[key]?.weight??weight} disabled={!onChange} onChange={e=>edit(key,{weight:e.target.value})}/></label>
        {!isModel&&[['score','Analyst rating (0–100)','number'],['reference','Evidence record or quote ID','text'],['reason','Reason for this rating','text'],['validThrough','Review valid through','date']].map(([id,text,type])=><label key={id} className="ec-field">{text}<input type={type} aria-label={label+' '+text} min={type==='number'?0:type==='date'?asOf:undefined} max={type==='number'?100:undefined} value={settings[key]?.[id]??''} disabled={!onChange} onChange={e=>edit(key,{[id]:e.target.value,reviewedOn:asOf,reviewRequired:false})}/></label>)}
        {!isModel&&settings[key]?.reviewRequired&&onChange&&<button type="button" onClick={()=>edit(key,{reviewedOn:asOf,reviewRequired:false})}>Confirm rating for this report version</button>}
      </div></details>)}
    <p>Each contribution is its rating multiplied by its share of the total weight. The investment verdict uses the order’s financial and evidence checks.</p>
  </details>
}
