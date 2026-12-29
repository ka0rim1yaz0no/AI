import ProductDataTable from './ProductDataTable.jsx'
import {RecordLink, recordDate} from './RecordLink.jsx'
import {useMarketplacePrices} from './marketplacePriceState.js'
import './productSourcing.css'

export default function ProductSourcing({report,onCheckoutEvidence}) {
  const {result}=useMarketplacePrices()
  const dossier = report.productEvidence || report.investmentContext?.dossier
  const sourcing = dossier?.aliexpress
  if (!sourcing) return null
  const capture = report.aliexpressCapture
  const only = sourcing.storefrontOnly || report.sourceScope==='aliexpress-only'
  const direct = sourcing.directChecks || []
  const isDead = row=>row.status==='dead' || [404,410].includes(row.httpStatus)
  const links = (sourcing.candidates || []).filter(row=>
    !['dead','invalid'].includes(result?.supplier?.linkChecks?.[row.recordUrl]?.linkStatus)
    && !direct.some(item=>item.url===row.recordUrl && isDead(item)))
  const suppliers = only ? [] : dossier.supplierLinks || []
  const supplierSearch = only ? null : report.marketplaceResearch?.supplierSearchUrl
  const destination = report.investmentContext?.deliveryDestination
  return <section className="product-sourcing tl-ali-sourcing" aria-label="AliExpress sourcing">
    <div className="tl-ali-head"><h3>{only?'AliExpress only':'AliExpress first'}</h3><RecordLink url={sourcing.searchUrl}>Search on AliExpress</RecordLink></div>
    {only && destination && <p className="tl-note">Ship to {destination}</p>}
    {direct.length>0 && <details className="tl-evidence tl-ali-source-checks">
      <summary>Direct AliExpress source checks ({direct.length})</summary>
      <ul>{direct.map(item=><li key={item.url}>
        {isDead(item)?item.sourceName:<RecordLink url={item.url}>{item.sourceName}</RecordLink>}
        <span>{item.httpStatus ? `HTTP ${item.httpStatus} · ` : ''}{item.status} · {recordDate(item.checkedAt)}</span>
        <p>{item.reason}</p>
      </li>)}</ul>
    </details>}
    {report.investmentContext?.photoIdentification && <p className="tl-note">Search based on visible product details.</p>}
    {links.length>0 && <details className="tl-evidence" open={only || undefined}>
      <summary>AliExpress listing leads ({links.length})</summary>
      <ul aria-label="AliExpress listing leads">{links.map(row=><li key={row.recordUrl}>
        <RecordLink url={row.recordUrl}>{row.sourceName || 'AliExpress'} item {row.listingId}</RecordLink>
      </li>)}</ul>
    </details>}
    {(suppliers.length>0 || supplierSearch) && <div className="tl-evidence">
      <p><strong>China sourcing alternatives</strong>{supplierSearch && <> · <RecordLink url={supplierSearch}>Search Made-in-China suppliers</RecordLink></>}</p>
      {suppliers.length>0 && <ul>{suppliers.map((supplier,i)=><li key={supplier.url}><RecordLink url={supplier.url}>
        {supplier.title || `Open supplier listing ${i+1}`}</RecordLink> · Listing lead</li>)}</ul>}
    </div>}
    {only && <ProductDataTable report={report} aliasCheckout/>}
    {only && onCheckoutEvidence && <button type="button" className="tl-button" onClick={onCheckoutEvidence}>Add AliExpress checkout evidence</button>}
    {capture?.issues?.map(issue=><p className="tl-note" key={issue}>{issue}</p>)}
    {only && !capture?.complete && <p className="tl-note">AliExpress checkout price, shipping and taxes remain unverified.</p>}
  </section>
}
