import {validDay} from './economicsRules.js'

export const factors = [
  ['demand','Demand',15], ['competition','Competitive position',10], ['margin','Contribution margin',15],
  ['sales','Expected sales',10], ['supplier','Supplier reliability',10], ['shipping','Shipping practicality',8],
  ['quality','Product quality',6], ['compliance','Regulatory feasibility',8], ['season','Seasonal fit',5],
  ['capital','Investment affordability',8], ['evidence','Evidence completeness',5],
]

function validNumber(value) {
  if (typeof value !== 'number' && !(typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value.trim()))) return null
  const result=Number(value)
  return Number.isFinite(result) && result >= 0 && result <= 100 ? result : null
}

function documented(record, asOf) {
  const reference=typeof record.reference==='string' ? record.reference.trim() : ''
  const reason=typeof record.reason==='string' ? record.reason.trim() : ''
  if (!reference || !reason || reference===reason || /^https?:\/\/\S+$/i.test(reason)) return false
  if (/^https?:/i.test(reference)) {
    try {
      const url=new URL(reference)
      if (url.username || url.password || url.pathname==='/' && !url.search) return false
    } catch {return false}
  }
  return !record.reviewRequired && validDay(asOf) && validDay(record.reviewedOn) && validDay(record.validThrough) &&
    record.reviewedOn<=asOf && asOf<=record.validThrough
}

export function opportunityScore(settings={}, scenario={}, reviewed=0, asOf) {
  const percent = ratio => Math.min(100,Math.max(0,Math.round(100*ratio)))
  const modeled = {
    margin: Number.isFinite(scenario.margin) && Number.isFinite(scenario.target) && scenario.target>0 && !scenario.issues?.length ?
      [percent(scenario.margin/scenario.target),'Modeled contribution margin divided by target margin.'] : null,
    capital: Number.isFinite(scenario.upfront) && scenario.upfront>0 && Number.isFinite(scenario.available) && !scenario.issues?.length ?
      [percent(scenario.available/scenario.upfront),'Available cash after reserve divided by upfront cash.'] : null,
    evidence: [percent(reviewed/5),`${reviewed} of 5 material checks have documented findings.`],
  }
  const rows=factors.map(([key,label,initial])=>{
    const record=settings[key]||{}
    const weight=validNumber(record.weight)??initial
    const isModel=Object.hasOwn(modeled,key)
    const score=isModel ? modeled[key]?.[0]??null : documented(record,asOf) ? validNumber(record.score) : null
    return {key,label,weight,score,isModel,reason:isModel?modeled[key]?.[1]:record.reason}
  })
  const total=rows.reduce((v,r)=>v+r.weight,0)
  const covered=rows.reduce((v,r)=>v+(r.score!=null?r.weight:0),0)
  const weighted=rows.map(row=>({...row,points:total>0 && row.score!=null?row.score*row.weight/total:null}))
  return {rows:weighted,coverage:total?percent(covered/total):0,
    score:total>0 && covered===total?Math.round(weighted.reduce((v,r)=>v+(r.points??0),0)*10)/10:null}
}
