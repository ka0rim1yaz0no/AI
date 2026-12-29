import {RecordLink,checkedDate,recordDate} from './RecordLink.jsx'

const usd=new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'})
const price=cents=>usd.format(cents/100)

function conclusion(f) {
  if(!f.possible)return 'No room for a positive purchase price'
  if(f.eligible)return 'Factory delivery within the limit'
  if(f.loading)return 'Checking more China manufacturers…'
  if(f.best && f.room>=0)return 'Check the photo match before ordering'
  if(f.best)return 'Lowest factory delivery exceeds the limit'
  if(!f.postalCode)return 'Delivery area needs a single U.S. ZIP'
  return 'No confirmed factory delivery within the limit'
}

function FactoryOffer({quote,f,calc}){
  const {row,total,ali}=quote
  const room=f.limit==null?null:f.limit*f.quantity-total
  const contribution=f.proceeds==null?null:f.proceeds-Math.ceil(total/f.quantity)
  return <div className="bp-factory-offer">
    <strong>{price(total)} delivered</strong> · {ali?'AliExpress · ':''}<RecordLink url={row.url}>{row.title}</RecordLink>
    <p><RecordLink url={row.manufacturerUrl}>{row.supplier}</RecordLink> · {f.quantity} × {row.unit || 'listed unit'}
      {row.packQuantity>0 && ' · '+row.packQuantity+' per pack'}{room!=null &&
        (room===0?' · At the order limit':<> · {price(Math.abs(room))} {room<0?'over':'under'} the order limit</>)}</p>
    <p>{row.shippingIncluded?'Shipping and tax included':
      <>Goods {usd.format(row.goodsAmount)} + shipping {usd.format(row.shippingAmount)} + tax {row.purchaseTaxIncluded?'included':usd.format(row.purchaseTaxAmount)}</>}
      {' · '}<RecordLink url={row.importEvidence.url}>Duty included</RecordLink>
      {' · '}<RecordLink url={row.taxEvidence.url}>Tax</RecordLink>
      {row.freightEvidence && <> · <RecordLink url={row.freightEvidence.url}>Freight</RecordLink></>} · {checkedDate(row.checkedAt)}</p>
    {contribution!=null && f.eligible && room>=0 && <p>If this version sells for {usd.format(calc.sale)} with the same selling costs, it leaves <b>{price(contribution)}</b> per sale
      {' '}({(contribution/calc.sale).toFixed(1)}%){!calc.complete && ' before other expenses'}. Confirm the variant and resale price first.</p>}
  </div>
}

function PriceLead({lead,f}){
  const {row,role,low,high,qty}=lead
  const bulk=qty!=null && qty!==f.quantity
  const guide=role==='Price guide'
  return <li>
    <div><b>{role}</b> · {price(low)}{low!==high?'–'+price(high):''}{row.unit && ' / '+row.unit}
      <small><RecordLink url={row.url}>{row.title}</RecordLink></small>
      <small>{row.referenceUrl?<><RecordLink url={row.referenceUrl}>{row.sourceMethod} · {recordDate(row.priceDate||row.pageDate)}</RecordLink> · </>:
        <>{row.supplier || row.seller} · Checked {checkedDate(row.checkedAt)} · </>}
        {row.manufacturerEvidence?<RecordLink url={row.manufacturerEvidence.recordUrl}>Maker record</RecordLink>:
          row.manufacturerStatus==='manufacturer-declared'?'Item price only':'Factory unconfirmed'}</small>
    </div>
    <div>{bulk?<><b>{qty.toLocaleString('en-US')} units</b><small>{row.minOrderQuantity===qty?'Minimum order':'Price tier'} differs from your order. Excluded.</small></>:
      <><b>{price(f.limit-low)} maximum</b><small>Left for freight, tax and duty{guide || low!==high?' at the lowest listed price':''}. Check the pack and quantity.</small></>}</div>
  </li>
}

export function FactoryRow({buying}){
  const f=buying?.factories
  if(!f)return null
  if(f.automatic){
    if(!f.best)return null
    return <tr><th scope="row">Factory delivery</th><td>
      <strong>{buying.plan.photoBasis?'Possible match · ':''}ZIP {f.postalCode} · {f.quantity} ordered</strong>
      <FactoryOffer quote={f.best} f={f} calc={buying.calc}/>
    </td></tr>
  }
  const row=f.best?.row
  return <tr><th scope="row">China manufacturer search</th><td>
    <strong>{conclusion(f)}</strong>
    {f.possible && <p className="product-data-note">{price(f.limit)} per unit · {f.quantity} ordered{f.postalCode && ' · ZIP '+f.postalCode}
      {row && <> · <RecordLink url={row.url}>{row.supplier} · {price(f.best.total)} delivered</RecordLink> · {checkedDate(row.checkedAt)}</>}</p>}
    {!row && f.possible && f.leads.slice(0,2).map(({row:r,role,qty,low,high})=><p key={r.url} className="product-data-note">
      <RecordLink url={r.url}>{role} · {price(low)}{low!==high?'–'+price(high):''}</RecordLink>
      {qty && qty!==f.quantity?' · '+qty+'-unit tier excluded':' · Item only, up to '+price(f.limit-low)+' left for delivery costs'}
      {r.referenceUrl && <> · <RecordLink url={r.referenceUrl}>Price record</RecordLink></>} · {checkedDate(r.checkedAt)}</p>)}
  </td></tr>
}

export function FactoryAlternatives({buying}){
  const f=buying.factories
  if(!f)return null
  const {best,extra,leads,pages,shops,quantity,limit,shortfall}=f
  if(f.automatic){
    const factoryPrice=leads.find(l=>l.role==='Factory item' && l.qty===quantity)
    const newRecords=pages.length>0 || shops.length>0 || extra?.offers?.length>0 || extra?.priceGuides?.length>0
    return <section className="bp-auto" aria-label="Automatic supplier search" aria-busy={f.loading}>
      {f.loading?<small role="status">Checking additional China manufacturers for {quantity} {quantity===1?'unit':'units'}{f.postalCode && ' to '+f.postalCode}…</small>:<>
        {best && <><b>Factory delivery{f.postalCode && ' to '+f.postalCode}</b>
          <FactoryOffer quote={best} f={f} calc={buying.calc}/></>}
        {!best && factoryPrice && <p><b>{price(factoryPrice.low)} factory item</b> · <RecordLink url={factoryPrice.row.url}>{factoryPrice.row.supplier}</RecordLink>
          {' · '}{checkedDate(factoryPrice.row.checkedAt)} · Before shipping, duty and tax</p>}
        {shops.map(r=><p key={r.url}><RecordLink url={r.url}>AliExpress · {r.title}</RecordLink>
          {' · '}<RecordLink url={r.recordUrl}>{r.manufacturer} catalog</RecordLink> · {checkedDate(r.checkedAt)}</p>)}
        {pages.map(r=><p key={r.url}><RecordLink url={r.url}>{r.title}</RecordLink>
          {r.minimumNote && <> · <b>{r.minimumNote}</b></>} · {checkedDate(r.checkedAt)} · Catalog only</p>)}
        {f.unavailable?<small>Additional factory search interrupted. Refresh to retry.</small>:extra?.searchesCompleted>0 &&
          <small>{extra.searchesCompleted} additional factory {extra.searchesCompleted===1?'search':'searches'} · {checkedDate(extra.checkedAt)}
            {newRecords?' · See manufacturer details in Product data':!best?' · No additional confirmed factory delivery':''}</small>}
      </>}
    </section>
  }
  return <section className="bp-factories" aria-label="China manufacturer search" aria-busy={f.loading}>
    <header><div><small>China manufacturers · AliExpress first{f.postalCode && ' · ZIP '+f.postalCode}</small>
      <strong role="status">{conclusion(f)}</strong></div>
      {f.possible && <div><b>{price(limit)} / unit</b><small>{quantity>1?price(limit*quantity)+' for '+quantity+' units':'Delivered limit'}</small></div>}</header>
    {!f.possible?<p>Selling costs and the margin reserve consume the resale price. Adjust those first.</p>:<>
      {shortfall>0 && <p>The selected {f.delivered?'delivery':'purchase cost'} is <b>{price(shortfall)} over</b> per unit.
        {f.proceeds!=null && <> At the limit, {price(f.proceeds-limit)} remains per sale after the costs counted above.</>}</p>}
      {f.missingSelling && <p>This ceiling still needs to cover missing selling charges. The margin is unconfirmed.</p>}
      {buying.calc.estimates && !buying.transaction && <p>This comparison uses the selling estimates above. Check postage and fees for the replacement pack.</p>}
      {best && <FactoryOffer quote={best} f={f} calc={buying.calc}/>}
      {f.ordered.length>1 && <details><summary>More delivered offers ({f.ordered.length-1})</summary>
        {f.ordered.slice(1).map((q,i)=><FactoryOffer key={i} quote={q} f={f} calc={buying.calc}/>)}</details>}
      {leads.length>0 && <><p>Item prices to check separately</p><ul>{leads.map(l=><PriceLead key={l.row.url} lead={l} f={f}/>)}</ul></>}
      {shops.map(r=><p key={r.url}><RecordLink url={r.url}>AliExpress · {r.title}</RecordLink>
        {' · '}<RecordLink url={r.recordUrl}>{r.manufacturer} catalog</RecordLink> · {checkedDate(r.checkedAt)} · Checkout unconfirmed</p>)}
      {pages.map(r=><p key={r.url}><RecordLink url={r.url}>{r.title}</RecordLink>
        {r.minimumNote && <> · <b>{r.minimumNote}</b></>} · {checkedDate(r.checkedAt)} · Catalog only</p>)}
      {!f.eligible && !f.loading && <p>Hold off until one manufacturer confirms the exact pack and a {price(limit*quantity)} or lower order total including shipping, tax and duty.</p>}
      {f.unavailable && <small>Extra searches couldn’t finish. Refresh marketplace prices to retry.</small>}
      {extra?.searchesCompleted>0 && <small>{extra.searchesCompleted} of {extra.searchesAttempted} additional searches completed · {extra.pagesAttempted?extra.pagesAttempted+' catalog pages attempted':'No relevant catalog links returned'} · {checkedDate(extra.checkedAt)}</small>}
    </>}
  </section>
}
