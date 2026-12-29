import {confirmedZip,stateTaxEvidence} from './aliPriceHighlights.js'

// The comparison export never converts an estimate into a payable amount.
// Keep SKU identifiers inside links so spreadsheets cannot round them.
export const availabilityLabels={
  'out-of-stock':'Out of stock',
  'no-us-shipping':'Does not ship to the US',
  'not-orderable':'Cannot order this option',
  'no-shipping-rate':'US shipping rate unconfirmed',
  'other-origin':'Outside the requested origin',
}

function cell(value){
  const text=String(value??'').replace(/[\u0000-\u001f]/g,' ').trim()
  const safe=/^[=+@-]/.test(text)?"'"+text:text
  return '"'+safe.replaceAll('"','""')+'"'
}

const amount=value=>Number.isFinite(value)&&value>=0?value.toFixed(2):''
// A checkout applies only to its own ZIP. Country estimates stay separate
// from the amount paid, even when a seller has an explicit duty policy.
export function dutyDetails(r,postalCode,now=Date.now()){
  if(r.availabilityReason)return {}
  const confirmed=confirmedZip(r,postalCode)
  const d=confirmed||postalCode&&!r.newShopper&&r.delivery?.postalCode===postalCode&&
    ['estimate','subtotal'].includes(r.delivery.kind)?r.delivery:null
  const review=postalCode&&!confirmed&&r.dutyReview?.postalCode===postalCode&&Date.parse(r.dutyReview.expiresAt)>now?r.dutyReview:null
  const taxRule=stateTaxEvidence(r.taxRule||r.stateTaxRule,postalCode,now)
  const shipping=d?.shippingIncluded?null:d?.shippingEstimate??r.shipping??(r.shippingCountry==='US'?r.countryShipping:null)
  const tax=d?.taxIncluded?null:d?.salesTax??taxRule?.amount
  const conflict=!confirmed&&(r.dutyConflict||review?.status==='conflict'||r.dutyIncluded&&r.dutyExcluded)
  const included=confirmed?d.dutyIncluded:r.covered||d?.dutyIncluded||review?.status==='included'||r.dutyIncluded&&r.dutyBasis
  const separate=confirmed?!d.dutyIncluded:r.excluded||d?.dutyExcluded||review?.status==='separate'||r.dutyExcluded&&r.dutyBasis
  const coverage=conflict||included&&separate?'Conflict':included?'Included':separate?'Extra':'Unknown'
  const scenario=d?.kind==='subtotal'?d.ifDutyExtra:d?.kind==='estimate'?d:null
  const estimate=!confirmed&&coverage!=='Conflict'&&tax!=null&&shipping!=null
  const estimatedDuty=estimate&&coverage!=='Included'?(scenario?.duty??review?.duty):null
  const estimatedTotal=estimate?(scenario?.total??review?.withDuty):null
  return {confirmed,coverage,shipping,tax,review,estimatedDuty,estimatedTotal,
    duty:confirmed&&!d.dutyIncluded?d.duty:null,
    checkedAt:d?.checkedAt||review?.checkedAt||r.checkedAt,
    dutySource:d?.dutyEvidence?.recordUrl||review?.sourceUrl||r.dutyEvidence?.recordUrl||r.url,
    taxSource:d?.taxEvidence?.recordUrl||taxRule?.recordUrl,
    lineUrl:d?.lineUrl||review?.lineUrl,hts:d?.hts||review?.hts,
    originAssumed:d?.originAssumed??review?.originAssumed}
}

export function offerCsv(rows,postalCode,now=Date.now()){
  const records=[['Seller','Product','Variant','Warehouse','US destination ZIP','Offer status','Item USD',
    'Delivery scope','Shipping USD','Sales tax USD','Duty coverage','Confirmed total USD','Checked UTC','AliExpress SKU link',
    'Duty USD','Estimated duty USD','Estimated total USD','Estimate basis','Shipping included','Tax included',
    'Duty source','Tax source','HTS source','Public check']]
  for(const r of rows){
    const d=r.delivery
    const data=dutyDetails(r,postalCode,now)
    const {confirmed,shipping,tax,coverage,estimatedTotal}=data
    const status=availabilityLabels[r.availabilityReason]||(r.newShopper?'New shoppers only':'Regular')
    const basis=coverage==='Unknown'?'If duty is extra':coverage==='Included'?'Duty included':'Separate duty'
    const warehouse=r.shipsFrom||(r.shipsFromCountry==='CN'?'China':r.shipsFromCountry)
    records.push([r.seller||r.store,r.title,r.variant,warehouse,postalCode,status,amount(r.price),
      confirmed?'ZIP':Number.isFinite(shipping)?'US only':'',amount(shipping),amount(tax),
      coverage,confirmed?amount(d.total):'',data.checkedAt||r.checkedAt,r.url,amount(data.duty),
      amount(data.estimatedDuty),amount(estimatedTotal),estimatedTotal!=null?basis+(data.originAssumed?' · Assumes Chinese origin':''):'',
      confirmed&&d.shippingIncluded?'Yes':'',confirmed&&d.taxIncluded?'Yes':'',
      data.dutySource,data.taxSource,data.lineUrl,data.review?.publicCheck])
  }
  return records.map(row=>row.map(cell).join(',')).join('\r\n')+'\r\n'
}
