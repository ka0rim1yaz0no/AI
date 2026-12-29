import {marginPlan} from './buyingPlan.js'

const blank=value=>value==null || value===''
const money=value=>/^\d{1,9}(?:\.\d{1,2})?$/.test(String(value))
const percent=value=>money(value) && Number(value)<100
const cents=amount=>Math.round(Number(amount)*100)
const usd=value=>value==null?null:value/100

// Convert the dated no-store record into cent intervals. Split on the
// per-order threshold too, since that charge can jump at a boundary.
function rateIntervals(schedule) {
  if(schedule?.marketplace!=='ebay-us' || schedule.plan!=='no-store' || !schedule.generalReference ||
    schedule.currency!=='USD' || schedule.status!=='sourced' || !schedule.recordUrl ||
    !Array.isArray(schedule.rateTiers) || !Array.isArray(schedule.orderFeeTiers) ||
    schedule.orderTotalOverride || schedule.orderRatePercent || schedule.minimumFee)return null
  const intervals=[]
  let from=0, accrued=0
  for(const tier of schedule.rateTiers){
    if(!percent(tier?.percent) || (tier.through!==null && !money(tier.through)))return null
    const rate=cents(tier.percent), end=tier.through===null?Infinity:cents(tier.through)
    if(end<=from || !Number.isFinite(from))return null
    let lower=0
    for(const flat of schedule.orderFeeTiers){
      if(!money(flat?.amount) || (flat.through!==null && !money(flat.through)))return null
      const upper=flat.through===null?Infinity:cents(flat.through)
      if(upper<=lower)return null
      const start=Math.max(from,lower)+1, stop=Math.min(end,upper)
      if(start<=stop)intervals.push({start,stop,rate,offset:accrued-from*rate+cents(flat.amount)*10000})
      lower=upper
    }
    if(lower!==Infinity)return null
    accrued+=(end-from)*rate
    from=end
  }
  return from===Infinity?intervals:null
}

// The first price covering both charges can differ from the simple
// division by one cent. Find it within each rate band after fee rounding.
function firstPrice(fixed,goal,bands,rounding){
  for(const {start,stop,offset,rate} of bands){
    const share=10000-rate-goal
    if(share<=0)continue
    const lower=fixed*10000+offset-(9999-rounding)
    if(!Number.isSafeInteger(lower))return null
    let price=Math.max(start,Math.ceil(lower/share))
    const end=Math.min(stop,Math.floor(Number.MAX_SAFE_INTEGER/10000))
    while(price<=end){
      const fee=Math.floor((price*rate+offset+rounding)/10000)
      if(price-fee-Math.ceil(price*goal/10000)>=fixed)return price
      price++
    }
  }
  return null
}

// Round each fee up to a cent for a conservative threshold. A blank field
// remains a cost that must fit inside the allowance, even when it is positive.
export function unitEconomics(choice,inputs,screen=null) {
  const {sale,margin,budget,quantity=1,sellingFeePercent,extras}=inputs
  const item=choice?.amount
  const delivered=['delivered','factory'].includes(choice?.kind)
  const model=delivered && Number(quantity)===1 && inputs.useEstimate!==false ? screen:null
  const schedule=blank(sellingFeePercent)?rateIntervals(model?.schedule):null
  const estimatedPostage=Boolean(blank(inputs.otherCost) && model?.postage?.status==='sourced' &&
    model.postage.recordUrl && model.postage.currency==='USD' && money(model.postage.amount) && model.postage.amount>0)
  const otherCost=estimatedPostage?model.postage.amount:inputs.otherCost
  const inbound=delivered?null:inputs.inbound
  const base=marginPlan(item,sale,margin,budget,quantity)
  if(!base || ![inbound,otherCost,extras].every(v=>blank(v)||money(v)) ||
    !(blank(sellingFeePercent)||percent(sellingFeePercent)))return null
  const missing=[]
  if(!choice) missing.push('purchase price')
  if(!delivered && blank(inbound))missing.push(choice?.kind==='subtotal'?'duty and clearance':'inbound shipping, tax and duty')
  if(blank(sellingFeePercent) && !schedule)missing.push('selling fees')
  if(blank(otherCost))missing.push('outbound shipping')
  if(blank(extras))missing.push('other costs')
  const fixed=[item,inbound,otherCost,extras].filter(n=>!blank(n)).reduce((sum,n)=>sum+cents(n),0)
  const feeRate=blank(sellingFeePercent)?null:cents(sellingFeePercent)
  const rate=cents(margin)
  const bands=schedule || [{start:1,stop:Infinity,rate:feeRate??0,offset:0}]
  const rounding=schedule?5000:9999
  const blocked=bands.every(b=>b.rate+rate>=10000)
  const required=choice?firstPrice(fixed,rate,bands,rounding):null
  const covered=choice?firstPrice(fixed,0,bands,rounding):null
  if(choice && (!covered || !required && !blocked))return null
  const estimates=Boolean(schedule || estimatedPostage)
  const sellingKnown=(schedule || feeRate!=null) && !blank(otherCost)
  const complete=missing.length===0
  function at(price){
    const band=bands.find(b=>price<=b.stop)
    const fee=feeRate==null && !schedule?null:Math.floor((price*band.rate+band.offset+rounding)/10000)
    const ceiling=Math.floor(price*(10000-rate)/10000)
    const balance=ceiling-fixed-(fee??0)
    const contribution=complete ? price-fixed-fee : null
    // The margin reserve is a goal, never an expense. Show the per-order
    // result after identified charges separately from the target gap.
    const afterCharges=delivered && sellingKnown?usd(price-fixed-fee):null
    const maxDelivered=sellingKnown?usd(ceiling-fee-cents(otherCost)-(blank(extras)?0:cents(extras))):null
    return {sale:usd(price),ceiling:usd(ceiling),fee:usd(fee),room:usd(balance),contribution:usd(contribution),afterCharges,
      maxDelivered,marginAfterCharges:afterCharges!=null && price>0?(price-fixed-fee)*100/price:null,
      contributionMargin:complete && price>0 ? contribution/price*100:null}
  }
  const current=blank(sale)?null:at(cents(sale))
  const stress=current?[90,100,110].map(n=>at(Math.round(cents(sale)*n/100))):[]
  const acquisition=choice?cents(item)+(blank(inbound)?0:cents(inbound)):null
  const minimum=usd(required)
  const breakEven=complete?usd(covered):null
  return {...base,...current,minimum,breakEven,stress,complete,missing,delivered,
    covered:usd(covered),estimates,estimatedFee:Boolean(schedule),estimatedPostage,
    outbound:blank(otherCost)?null:Number(otherCost),sellingKnown,
    acquisition:usd(acquisition),hasInbound:delivered||!blank(inbound),
    orderCost:acquisition!=null && Number.isSafeInteger(acquisition*quantity)?usd(acquisition*quantity):null,
    blocked, fixed:usd(fixed),
    // List price needed to preserve the target after a 10% markdown.
    markdownFloor:required!=null?usd(Math.ceil(required*10/9)):null}
}
