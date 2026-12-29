import {ChevronDown} from 'lucide-react'
import AliRouteNote from './AliRouteNote.jsx'
import {RecordLink,checkedDate,recordDate} from './RecordLink.jsx'
import {useMarketplacePrices} from './marketplacePriceState.js'
import {storeName} from './storeOffers.js'
import {selectionKey} from './aliVariant.js'
import {sameVariantOffers,stateTaxEvidence,selectedAliPrice} from './aliPriceHighlights.js'
import {availabilityLabels,dutyDetails,offerCsv} from './aliOfferExport.js'

const usd=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'})
const label=r=>storeName(r,'AliExpress')||r.store||r.title||'AliExpress listing'
const money=n=>Number.isFinite(n)?usd.format(n):'Unknown'
const levels={0:'Verified ZIP totals',1:'Estimated delivery',2:'Subtotals · Duty coverage unknown',3:'Item + US shipping',4:'Item prices'}
const displayPrice=r=>r.tier===4?r.price:r.value??r.price
const firstOffer=g=>g.rows?.[0]||g.conditional?.[0]
const priceLabel=r=>money(displayPrice(r))+({0:' total',1:' estimated',2:' subtotal',3:' subtotal',4:' item'}[r.tier]||' advertised')
function DutyNote({data,compact=false,promo=false}){
  const {coverage,estimatedDuty,estimatedTotal,review,originAssumed,hts,lineUrl}=data
  if(data.confirmed)return null
  const check=review?.publicCheck
  if(coverage==='Conflict')return <small>Conflicting duty statements. No duty added.</small>
  if(!check&&estimatedTotal==null)return null
  const extra=coverage==='Unknown'
  return <small className="ali-duty-note">
    {check&&<>{check}{estimatedTotal!=null?' · ':''}</>}
    {estimatedTotal!=null&&<>
      {promo&&'If eligible · '}
      {extra?'If billed separately, ':coverage==='Included'?'Duty included · ':''}
      {estimatedDuty!=null&&<>est. duty {money(estimatedDuty)} · </>}
      <b>Est. total {money(estimatedTotal)}</b>
      {hts&&<> · {compact?'HTS '+hts:<RecordLink url={lineUrl}>HTS {hts}</RecordLink>}</>}
      {originAssumed&&' · Assumes Chinese origin'}
    </>}
  </small>
}

function Charges({row}){
  const d=row.delivery
  const estimated=d?.kind==='estimate'
  const data=dutyDetails(row,row.postalCode)
  const dutyIncluded=data.coverage==='Included'
  const {shipping,tax}=data
  const quantity=d?.quantity??row.quantity??1
  const goods=Math.round(row.price*100)*quantity/100
  return <>
    <dl className="ali-charge-strip">
      <div><dt>Item{quantity>1?' × '+quantity:''}</dt><dd>{money(goods)}</dd></div>
      <div><dt>{data.confirmed?'Shipping':'US shipping'}</dt><dd>{d?.shippingIncluded?'Included':money(shipping)}</dd></div>
      <div><dt>Tax</dt><dd><RecordLink url={data.taxSource}>
        {d?.taxIncluded?'Included':money(tax)}</RecordLink></dd></div>
      <div><dt>{estimated&&!dutyIncluded?'Est. duty':'Duty'}</dt><dd>
        <RecordLink url={estimated&&!dutyIncluded?data.lineUrl:data.dutySource}>
          {data.duty!=null?money(data.duty):estimated&&data.estimatedDuty!=null?money(data.estimatedDuty):
            data.coverage==='Unknown'?'Unconfirmed':data.coverage}</RecordLink></dd></div>
    </dl>
    <DutyNote data={data}/>
    <AliRouteNote review={data.review}/>
    {data.confirmed?<small>Shipping, tax and duty accounted for · ZIP {d.postalCode} · {d.kind==='checkout'?'Checkout':'Seller quote'}</small>:
      <small>{dutyIncluded?'Duty is already included. ':estimated?'Estimated duty added once. ':'No duty added to this subtotal. '}
        US-wide rate. Checkout for ZIP {row.postalCode} unconfirmed. Carrier or entry fees may apply.</small>}
  </>
}
export function sellerLocation(r){
  if(r.mainland)return r.role==='manufacturer'?'China manufacturer':'Mainland China store'
  const location={HK:'Hong Kong',TW:'Taiwan',MO:'Macao'}[r.sellerCountry]||r.sellerCountry
  return (location?location+' store':'Store location unconfirmed')+' · Ships from China'
}

function UnavailableOffers({rows=[],postalCode,offers=[]}){
  if(!rows.length&&!offers.length)return null
  function download(){
    const url=URL.createObjectURL(new Blob(['\ufeff',offerCsv([...offers,...rows],postalCode)],{type:'text/csv;charset=utf-8'}))
    const link=document.createElement('a')
    link.href=url
    link.download='AISSISTLY-AliExpress-offers.csv'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  const count=offers.length+rows.length
  const downloadButton=<button type="button" onClick={download}>Download {count} {count===1?'offer':'offers'} as CSV</button>
  if(!rows.length)return <div className="ali-export">{downloadButton}</div>
  return <details className="ali-unavailable">
    <summary>Unavailable offers ({rows.length})</summary>
    <small>Each row is a separate option or warehouse. These prices are for reference only and don’t affect your totals.</small>
    {downloadButton}
    <ul>{rows.map(r=><li key={r.url}>
      <RecordLink url={r.url}>{label(r)}</RecordLink>
      <b>{availabilityLabels[r.availabilityReason]||'Unavailable'}</b>
      <small>{[r.shipsFrom&&r.shipsFrom+' warehouse',r.variant,checkedDate(r.checkedAt)].filter(Boolean).join(' · ')}</small>
      <OfferTerms row={r} postalCode={postalCode||r.postalCode}/>
    </li>)}</ul>
  </details>
}

function OfferTerms({row,postalCode,welcome=false}){
  const rule=stateTaxEvidence(row.stateTaxRule,postalCode)
  const included=!!row.dutyBasis&&row.dutyIncluded===true&&!row.dutyExcluded&&!row.dutyConflict
  const excluded=!!row.dutyBasis&&row.dutyExcluded===true&&!row.dutyIncluded&&!row.dutyConflict
  const shipping=row.shippingCountry==='US'&&Number.isFinite(row.countryShipping)&&row.countryShipping>=0
  const noRoute=row.availabilityReason==='no-us-shipping'
  return <><small className="ali-offer-terms">
    {(welcome||row.newShopper)&&<><strong>New shoppers only</strong>{' · '}</>}
    {row.onePerShopper&&'One per buyer · '}
    {row.price>0&&Number.isFinite(row.price)?money(row.price)+(row.availabilityReason?' listed':' item'):'Item price unconfirmed'}
    {!noRoute&&row.availabilityReason!=='no-shipping-rate'&&
      (shipping?' · US shipping '+money(row.countryShipping):' · US rate unconfirmed')}
    {!noRoute&&(rule?<> · <RecordLink url={rule.recordUrl}>Oregon tax {money(rule.amount)}</RecordLink></>:' · Tax unconfirmed')}
    {!noRoute&&((included||excluded)?<> · <RecordLink url={row.dutyEvidence?.recordUrl||row.url}>Duty {included?'included':'extra'}</RecordLink></>:
      ' · Duty unconfirmed')}
  </small>
  {welcome&&<DutyNote data={dutyDetails(row,postalCode)} promo/>}</>
}

function SellerComparison({row,options,variant,conditional,postalCode}){
  const {stores,winner:paid,lowestConfirmed}=sameVariantOffers(options,row)
  const sellers=stores.map(r=>({r,data:dutyDetails(r,postalCode)}))
  const confirmed=sellers.filter(({data})=>data.confirmed)
  if(!paid&&stores.length+conditional.length<2)return null
  const refs=new Map()
  for(const {data} of sellers){
    if(data.lineUrl&&data.hts)refs.set(data.lineUrl,'HTS '+data.hts)
    if(data.taxSource)refs.set(data.taxSource,'Sales tax')
  }
  return <section className="ali-same-option" aria-label="Same variant sellers">
    <strong>{paid?<>Lowest confirmed duty-paid total · {money(paid.value)} · <RecordLink url={paid.url}>{label(paid)}</RecordLink></>:
      'No confirmed duty-paid total'}{postalCode&&' · '+postalCode}</strong>
    {lowestConfirmed&&lowestConfirmed!==paid&&<small>Lowest confirmed ZIP total · {money(lowestConfirmed.value)} · {label(lowestConfirmed)} · Duty listed separately</small>}
    <small>{stores.length?confirmed.length+' of '+stores.length+' regular '+(stores.length===1?'seller':'sellers')+' with confirmed totals':
      'No regular offers'} · {variant||row.variant}</small>
    {stores.length>0&&<ul>{sellers.map(({r,data})=>{
      const d=r.delivery
      const tax=d?.taxIncluded===true?'included':money(data.tax)
      const duty=data.duty!=null?money(data.duty):data.coverage==='Unknown'?'unconfirmed':data.coverage.toLowerCase()
      return <li key={r.url}>
        <RecordLink url={r.url}>{label(r)}</RecordLink>
        <b>{priceLabel(r)}</b>
        <small>{r.variant} · {checkedDate(data.checkedAt)}</small>
        <small>{r.tier===4?'Item only · Delivery total unconfirmed':
          <>Item {money(r.price)} · {data.confirmed?'Shipping':'US shipping'} {d?.shippingIncluded===true?'included':money(data.shipping)} · Tax {tax} · Duty {duty}</>}</small>
        <DutyNote data={data} compact/>
        <AliRouteNote review={data.review}/>
      </li>
    })}</ul>}
    {refs.size>0&&<div className="ali-duty-sources">{[...refs].map(([url,text])=>
      <RecordLink key={url} url={url}>{text}</RecordLink>)}</div>}
    {sellers.some(({data})=>data.estimatedTotal!=null)&&<small>Estimates use US rates. Additional carrier or entry fees may apply.</small>}
    {conditional.length>0&&<div className="ali-conditional">
      <b>New shoppers only · Excluded from ranking</b>
      {conditional.map(r=><div key={r.url}>
        <RecordLink url={r.url}>{label(r)}</RecordLink>
        <small>{r.variant} · {checkedDate(r.checkedAt)}</small>
        <OfferTerms row={r} postalCode={postalCode} welcome/>
      </div>)}
    </div>}
  </section>
}

function CheckoutCheck({row}){
  const {checkout,result}=useMarketplacePrices()
  if(!checkout||checkout.target.expected.url!==row.url||checkout.target.expected.price!==row.price||
    row.tier===0||checkout.target.publishedOnly)return null
  const {expected,route}=checkout.target
  const scan=result?.supplier?.deliverySearch
  const {otherPrice,ready,connect,session,scanning,status,linkTab}=checkout
  const preview=checkout.row
  const shareable=!!navigator.mediaDevices?.getDisplayMedia&&window.isSecureContext
  if(preview)return <small>{preview.method==='paste'?'Copied summary':'Order preview'} · {
    preview.importIncluded?'Import charges included':'Import charges '+money(preview.duty)
  } · {preview.postalCode?'Excluded from verified totals':'ZIP '+expected.postalCode+' unconfirmed'}.</small>
  return <div className="ali-duty-check">
    {scan?.itemIdsSearched>0&&<details>
      <summary>Automatic duty check · No tab required</summary>
      <small>SKU {expected.sku}{route?' · '+route:''} · ZIP {expected.postalCode}</small>
      {scan.alternativeListings!=null&&<small>Additional AliExpress listings read: {scan.alternativeRead} of {scan.alternativeListings}.</small>}
      <small>Across offers, searched {scan.itemIdsSearched} listing IDs and {scan.skuIdsSearched||0} SKU IDs.
        {scan.termsSearchCompleted===true?' Also searched by product name and import terms.':''}
        {scan.termsSearchCompleted===false?' The search by import terms did not finish.':''}
        {' '}Seller pages attempted: {scan.linkedPagesAttempted||0}. {checkedDate(scan.checkedAt)}</small>
      <small>{row.covered?'The offer states duty is included.':row.excluded?'The offer excludes duty.':
        'No matching duty statement found.'} Public offers and private checkout totals are shown separately.</small>
    </details>}
    {otherPrice&&<small role="status">{otherPrice}</small>}
    {scanning||session||ready&&status?<small>{status||'Connected checkout checks automatically when you return.'}</small>:
      ready?<button type="button" onClick={connect}>Check duty at checkout</button>:
      shareable&&<details>
        <summary>Check duty at checkout</summary>
        <small>Open the seller link above and stop at the order summary. Show the selected option, ZIP {expected.postalCode} and USD total. Connect that tab once for automatic checks when you return. The reader runs on your device and never places an order.</small>
        <button type="button" onClick={linkTab}>Connect AliExpress tab</button>
      </details>}
  </div>
}

// Both views share one selection within this lookup. An advertised price
// is for comparison only and must never be sent to the margin calculator.
export default function AliItemPicker({inline=false}){
  const {aliPrices,selectedPrice,selectPrice,result}=useMarketplacePrices()
  const {sellerGroups=[],deliveryOptions=[],listingOptions=[],pickerOptions=[],
    trackedOptions=[],observedListings=[],recentOptions=[]}=aliPrices||{}
  const groups=sellerGroups.filter(firstOffer)
  const {active}=selectedAliPrice(aliPrices,selectedPrice)
  const storeOptions=active?(active.rows||[]):deliveryOptions
  // A second listing from one shop can be its prepaid winner. Keep the
  // picker at one row per shop and link to that offer in the comparison.
  const otherPaid=active?.dutyPaid&&!storeOptions.includes(active.dutyPaid)?active.dutyPaid:null
  const conditional=active?.conditional||[]
  const unavailable=active?active.unavailable:aliPrices?.unavailableOptions
  const sellerCount=storeOptions.length+conditional.length
  const recentRows=active?recentOptions.filter(r=>r.variantGroup===active.key):recentOptions
  const rows=active?[...storeOptions,...conditional,...recentRows]:pickerOptions.length?pickerOptions:recentRows
  const first=rows[0]
  const destination=result?.customs?.postalCode||result?.supplier?.chinaSourcing?.postalCode
  if(!first)return <UnavailableOffers rows={unavailable} postalCode={destination}/>
  const row=rows.find(r=>r.url===selectedPrice)||first
  const exact=storeOptions.includes(row)
  const welcome=conditional.includes(row)
  const tracked=trackedOptions.includes(row)
  const observed=observedListings.includes(row)
  const recent=recentRows.includes(row)
  const name=label(row)
  const mixed=!active&&new Set(storeOptions.map(selectionKey)).size>1
  const duplicate=r=>r.sku&&storeOptions.some(o=>o.sku!==r.sku&&o.variant===r.variant&&label(o)===label(r))
  const zip=row.delivery?.postalCode||row.postalCode||first.postalCode||(active&&destination)
  const title=inline?'Compare AliExpress offers':'AliExpress prices'
  const heading=welcome?'New shoppers only':recent?'Previously checked · Item only':tracked?'Last tracked item':observed?'Last observed listing':row.tier===0?'Lowest verified total':row.tier===1?'Lowest estimate':
    row.tier===2||row.tier===3?'Lowest subtotal':exact?'Lowest matched item':'Lowest advertised'
  const group=(list,title,suffix)=>list.length>0&&<optgroup key={title} label={title}>
    {list.map(r=><option key={r.url} value={r.url}>
      {suffix?money(r.price)+' '+suffix:priceLabel(r)} · {label(r)}{r.variant?' · '+r.variant:''}{duplicate(r)?' · SKU '+r.sku:''}{r.mainland&&r.role==='manufacturer'?' · China manufacturer':''}
    </option>)}
  </optgroup>
  return <div className={'ali-item-picker'+(inline?' ali-item-inline':'')}>
    <div className="ali-picker-heading">
      <b>{title} {active?'· '+sellerCount+(sellerCount<5?' of 5':'')+' sellers':storeOptions.length?'('+rows.length+')':
        listingOptions.length?'· Listing leads':'· Previous checks'}{zip?' · '+zip:''}</b>
      {row===first||exact&&row.tier===first.tier&&displayPrice(row)===displayPrice(first)?<span>{heading} · {money(displayPrice(first))}</span>:
        <button type="button" onClick={()=>selectPrice(first.url)}>Back to {money(displayPrice(first))}</button>}
    </div>
    {conditional.length>0&&<small>{storeOptions.length} regular / {conditional.length} new shopper {conditional.length===1?'offer':'offers'}</small>}
    <div className={'ali-picker-fields'+(groups.length>1?' has-variants':'')}>
      {groups.length>1&&<label>
        <span>Product variant</span>
        <span className="ali-picker-control">
          <select aria-label={inline?'Compare product variants':'Product variant'} value={firstOffer(active).url}
            onChange={e=>selectPrice(e.target.value)}>
            {groups.map(g=><option key={g.key} value={firstOffer(g).url}>{g.variant}{!g.rows?.length?' · New shoppers only':''}</option>)}
          </select>
          <ChevronDown size={19} aria-hidden="true"/>
        </span>
      </label>}
      <label>
        {groups.length>1&&<span>Seller and price</span>}
        <span className="ali-picker-control">
          <select aria-label={inline?'Compare AliExpress item prices':'AliExpress lowest price by seller'}
            value={row.url} onChange={e=>selectPrice(e.target.value)}>
            {[0,1,2,3,4].map(tier=>group(storeOptions.filter(r=>r.tier===tier),levels[tier]))}
            {group(conditional,'New shoppers only · Excluded from ranking','item · New shoppers only')}
            {!active&&group(trackedOptions,'Tracked option · Item only','tracked')}
            {!active&&group(listingOptions,'Advertised prices · Check variant')}
            {!active&&group(observedListings,'Observed listings · Option unconfirmed','observed')}
            {group(recentRows,'Recent checks · Item only','item')}
          </select>
          <ChevronDown size={19} aria-hidden="true"/>
        </span>
      </label>
    </div>
    {active&&recentRows.length>0&&<small>{recentRows.length} recent {recentRows.length===1?'check':'checks'} shown separately from current sellers.</small>}
    <div className="ali-picker-detail" aria-live="polite">
      <RecordLink url={row.url}>{name}</RecordLink>
      <span>{recent?'Previously checked · Item only · '+row.variant:tracked||welcome?row.variant:exact?sellerLocation(row)+' · '+row.variant:
        'Listing only · Check option, seller location and eligibility'}</span>
      {tracked||observed?<RecordLink url={row.referenceUrl}>{row.sourceMethod} · {recordDate(row.observedAt)}</RecordLink>:
        <span>{checkedDate(row.checkedAt)}</span>}
    </div>
    {welcome?<div className="ali-conditional">
      <OfferTerms row={row} postalCode={zip} welcome/>
      <small>Eligibility depends on your buyer account. Excluded from regular prices, delivered totals and profit.</small>
    </div>:recent?<small>This seller was missing from the latest check. Shipping, tax and duty are excluded.</small>:
      tracked?<small>Regular price observed for this option. Current checkout price and delivery charges unconfirmed.</small>:
      observed?<small>Last observed listing price. The selected option, current price and delivery charges are unconfirmed.</small>:
      !exact&&row.title!==name&&<small>{row.title}</small>}
    {!exact&&!welcome&&!tracked&&!observed&&!recent&&row.optionLink&&<small>
      <RecordLink url={row.optionLink}>Open previously matched {row.previousOption.variant}</RecordLink>
      {' · '}The advertised price may be for a different option.
    </small>}
    {!exact&&!welcome&&!tracked&&!observed&&!recent&&row.optionLinks?.length>0&&<details>
      <summary>Previously matched {row.optionLinks[0].variant} · {row.optionLinks.length} seller options</summary>
      <small>These options share a label. The current listing price has no confirmed SKU.</small>
      {row.optionLinks.map(link=><small key={link.sku}><RecordLink url={link.url}>Open SKU {link.sku}</RecordLink></small>)}
    </details>}
    {exact&&row.tier<4&&<Charges row={row}/>}
    {inline&&(active||exact)&&<SellerComparison row={exact?row:first} options={otherPaid?[...storeOptions,otherPaid]:storeOptions} variant={active?.variant} conditional={conditional} postalCode={zip}/>}
    {!inline&&active?.dutyPaid&&active.dutyPaid!==row&&<small>Lowest confirmed duty-paid total · {money(active.dutyPaid.value)} · <RecordLink url={active.dutyPaid.url}>{label(active.dutyPaid)}</RecordLink></small>}
    {exact&&<CheckoutCheck row={row}/>}
    <UnavailableOffers rows={unavailable} postalCode={zip} offers={[...storeOptions,...conditional]}/>
    {exact&&mixed&&<small>Options differ. Compare the plug, size and pack before choosing.</small>}
    {!inline&&<small>{!storeOptions.some(r=>r.role==='manufacturer')&&'Manufacturer unconfirmed. '}
      {!welcome&&(!exact||row.tier===4)&&'Item prices exclude shipping, tax and duty.'}
      {exact&&!row.mainland&&'The buying plan uses mainland suppliers separately.'}</small>}
  </div>
}
