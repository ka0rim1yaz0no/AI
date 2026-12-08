import React from 'react'
import {EvidencePanel} from './EvidencePanel'

const terms = {
  legal_entity:'Registered entity', supplier_type:'Supplier type', manufacturing_location:'Manufacturing location',
  incoterm:'Incoterm', named_place:'Named place', production_lead_time:'Lead time', availability:'Availability',
  bulk_tier:'Quantity tier', effective_start:'Effective from', effective_end:'Effective through',
  quote_validity:'Quote valid through', certificates:'Certificates', supplier_verification:'Supplier check',
  sample_price:'Sample price as quoted', buyer_shipping:'Buyer shipping', shipping_to_zip_or_city:'Delivery area',
  coupon_and_membership:'Discount terms', tax_inclusion:'Tax basis', condition:'Condition', product_id:'Product ID',
  gtin_or_mpn:'GTIN or part number', material:'Material', dimensions:'Dimensions', weight:'Weight', capacity:'Capacity',
  color:'Color', brand:'Brand', manufacturer:'Manufacturer', model:'Model', permission_scope:'Source permission', observation_period:'Measurement period',
}

function OfferEvidence({row}) {
  const conditions = Object.entries(terms).filter(([k]) => row[k]).map(([k,label]) => label+' · '+row[k])
  const item = {status:row.status, label:row.basis, value:row.currency+' '+row.amount,
    kind:row.status==='sourced'?'record':'user-evidence', checkedAt:row.checked, observationDate:row.observed, country:row.country,
    sourceName:row.platform, source:row.recordUrl||row.locator, recordUrl:row.recordUrl, recordLocator:row.locator,
    currency:row.currency, variant:row.variant, packSize:row.pack, unit:row.pack?'per pack':'per listing', conditions:conditions.join(' · '),
    formula:row.pack?`${row.amount} ÷ ${row.pack} = ${row.unitPrice} ${row.currency} per item (rounded).`:undefined}
  return <EvidencePanel item={item}/>
}

export default function OfferComparison({comparison, hideAutomatic}) {
  if (!comparison) return null
  const records=comparison.records||[], groups=comparison.groups||[]
  if (hideAutomatic && records.length && records.every(row=>row.status === 'sourced')) return null
  return <section className="offer-comparison" aria-label="Offer comparison">
    {records.length>0 && <div className="offer-table-scroll" tabIndex="0" role="region" aria-label="Supplier and marketplace offers">
      <table className="product-data offer-table"><caption>Supplier and marketplace offers</caption>
        <thead><tr><th scope="col">Seller and product</th><th scope="col">Price per item</th><th scope="col">Terms and evidence</th></tr></thead>
        <tbody>{records.map((row,index)=><tr key={index}><th scope="row">#{index+1} {row.seller||row.platform}<small>{row.variant}</small><small>{row.platform} · {row.country}</small></th>
          <td><strong>{row.unitPrice?`${row.currency} ${row.unitPrice}`:'Pack size undisclosed'}</strong><small>{row.currency} {row.amount} {row.pack?'per pack of '+row.pack:'per listing'}</small>
            <small>{row.basis} · {row.status==='sourced'?'Verified record':'User-provided'}</small></td>
          <td>{row.moq && <strong>MOQ {row.moq} units</strong>}
            {row.goodsAtMoq && <small>{row.currency} {row.goodsAtMoq} for {row.moqOrderUnits} units</small>}
            <small>{[row.incoterm,row.named_place].filter(Boolean).join(' ')}</small>
            <small>{row.observed}{row.disputed?' · Conflicting terms':!row.current?' · Historical or validity unconfirmed':''}</small>
            <OfferEvidence row={row}/></td></tr>)}</tbody></table></div>}
    {records.some(row=>row.basis==='Supplier quote') && <p>To price an order in chat, enter “Use supplier offer 1 for 24 units” with your offer number and quantity.</p>}
    {groups.map((group,i)=><div className="offer-summary" key={i}><strong>{group.variant} · {group.basis}</strong>
      <p>{group.count} comparable {group.count===1?'observation':'observations'} in {group.country} · {group.start}{group.start!==group.end?' to '+group.end:''}</p>
      <p>Low {group.currency} {group.low} · Median {group.currency} {group.median} · High {group.currency} {group.high} per item</p>
      {group.terms&&<small>{Object.entries(group.terms).map(([key,value])=>terms[key]+' · '+value).join(' | ')}. Prices use the recorded item amount. Separately charged delivery is excluded.</small>}
      <details><summary>View evidence</summary>{(group.recordIndexes||[]).map(index=>{
        const row=records[index]
        return row && <div key={index}><p>{row.seller||row.platform} · {row.locator} · {row.observed}</p><OfferEvidence row={row}/></div>
      })}
        <small>Statistics use the unrounded price per item from each matching record above.</small></details>
    </div>)}
    {comparison.issues?.length>0 && <details><summary>Records needing review ({comparison.issues.length})</summary><ul>{comparison.issues.map((v,i)=><li key={i}>{v}</li>)}</ul></details>}
  </section>
}
