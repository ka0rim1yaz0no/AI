import {useEffect,useMemo,useState} from 'react'
import {choicesFor,retailFor,bestCostChoice,saleEvidence,recentSale} from './buyingPlan.js'
import {retailSample} from './retailSample.js'
import {unitEconomics} from './unitEconomics.js'
import {demandSignal} from './demandSignal.js'

// Local edits are scoped to this price lookup. Re-rendering an answer, or
// refreshing its sources, must not reset the analyst's selected scenario.
export function useBuyingPlan(result,plan,report) {
  const [draft,setDraft]=useState({})
  const [now,setNow]=useState(Date.now)
  useEffect(()=>{
    if(!result) return
    const update=()=>setNow(Date.now())
    update()
    const timer=setInterval(update,30000)
    document.addEventListener('visibilitychange',update)
    return ()=>{clearInterval(timer);document.removeEventListener('visibilitychange',update)}
  },[result])
  const enabled=result && !plan?.supplierOnly && plan?.direction!=='US_CN'
  const choices=useMemo(()=>enabled?choicesFor(result,now):[],[result,now,enabled])
  const choice=choices.find(c=>c.key===draft.selected) || bestCostChoice(result,choices,plan,report,now)
  const evidence=useMemo(()=>{
    if(!enabled)return null
    const {offer,matched,different}=retailFor(result,choice,now)
    const benchmark=offer || (!choice && result.webOffers?.find(row=>Date.parse(row.checkedAt)>now-300000 &&
      Date.parse(row.checkedAt)<=now+60000 && (!row.currency || row.currency==='USD') &&
      Number.isFinite(row.price) && row.price>0 && !row.blocked && !row.conflict && row.available!==false &&
      !row.conditionalPrice && !row.newShopper && !row.promotion && /^https:\/\//.test(row.url) &&
      (!row.expiresAt || Date.parse(row.expiresAt)>now)))
    const comparable=matched && !plan?.photoBasis
    const demand=demandSignal(report,choice,now)
    const resale=saleEvidence(result,choice,plan,report,now)
    const matches=resale?.sampleSales || []
    const sales=(result.resaleEvidence?.sales||[]).filter(r=>recentSale(r,now) &&
      r.priceRole==='marketplace-completed-sale' && r.saleState==='completed' && r.country==='US' &&
      r.transactionId && r.saleMarketType==='consumer-resale' &&
      !matches.some(m=>m.transactionId===r.transactionId && m.marketplace===r.marketplace))
    const references=(result.resaleEvidence?.references||[]).filter(r=>recentSale(r,now,true))
    return {choices,choice,offer,benchmark,comparable,different,demand,resale,sales,references,
      sample:retailSample(result,choice,now),
      delivered:choices.find(c=>c.kind==='delivered'||c.kind==='factory')}
  },[enabled,result,plan,choice,choices,now,report])
  if(!evidence) return null
  const {benchmark,comparable}=evidence
  const sold=evidence.resale?.sale
  const sale=draft.sale??String(plan.salePrice??sold?.amount??(comparable && !plan.photoBasis ? benchmark?.price??'' : ''))
  const margin=draft.margin??String(plan.targetMargin??20)
  // Import charges apply to one offer only. Never carry them from an
  // item-only price to another vendor or to a duty-paid delivery.
  const inputs={sale,margin,budget:plan.budget,quantity:plan.orderQuantity??1,useEstimate:draft.useEstimate??true,
    inbound:draft.imports?.[choice?.key]??'',
    sellingFeePercent:draft.sellingFeePercent??String(plan.sellingFeePercent??''),
    otherCost:draft.otherCost??String(plan.otherCost??''),extras:draft.extras??''}
  const update=(field,value)=>setDraft(prev=>{
    if(field==='inbound')return {...prev,imports:{...prev.imports,[choice.key]:value}}
    if(field==='weight')return {...prev,weights:{...prev.weights,[choice.key]:Number(value)}}
    if(field==='reset')return {selected:prev.selected}
    return {...prev,[field]:value}
  })
  const automaticSale=Boolean(sold && draft.sale==null && plan.salePrice==null)
  const transaction=automaticSale && evidence.resale.projectedNet!=null &&
    [inputs.sellingFeePercent,inputs.otherCost,inputs.extras].every(v=>v==='')
  const screen=evidence.resale?.screen
  const rates=screen?[screen.postage,...(screen.postage.alternatives||[])]:[]
  const weight=draft.weights?.[choice?.key]
  const postage=weight==null?rates[0]:rates.find(r=>r.weightLb===weight)
  const calc=unitEconomics(choice,inputs,screen && {...screen,postage})
  return {...evidence,now,inputs,update,calc,plan,transaction,postage,rates,weight,
    edited:Object.keys(draft).some(k=>k!=='selected'),
    earlierSelectionExpired:Boolean(draft.selected && draft.selected!==choice?.key),
    assumedMargin:draft.margin==null && plan.targetMargin==null,
    automaticSale,
    automaticAsk:!sold && draft.sale==null && plan.salePrice==null && sale!=='',
    carriedFields:report?.carriedPlanFields || []}
}
