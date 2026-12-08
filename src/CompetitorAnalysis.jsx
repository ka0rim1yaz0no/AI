import {EvidencePanel, verifiedURL} from './EvidencePanel'

const availabilityLabels = {'reported-available': 'Seller reports in stock', 'in-stock': 'In stock', 'backorder': 'Back order'}

function OrderFigure({item, empty}) {
  if (!item) return <small>{empty}</small>
  return <><strong>{item.value}</strong><small>{item.marketBasis || item.label}</small>
    <EvidencePanel item={item} ariaLabel={`View evidence for ${item.label}`}/>
  </>
}

export default function CompetitorAnalysis({analysis, expanded = false}) {
  if (!analysis) return null
  const groups = analysis.currencyGroups || []
  const conflicts = analysis.conflicts || []
  if (!groups.length && !conflicts.length && !expanded) return null
  return <details className="offer-comparison" open={expanded || undefined}>
    <summary>Competitor analysis</summary>
    {analysis.summary && <p>{analysis.summary}</p>}
    {groups.map((group, index) => <div className="offer-table-scroll" key={index}>
      <table className="product-data offer-table" aria-label={`Competitor offers in ${group.market}`}>
        <caption>{[group.market, group.currency, group.variant, group.condition].filter(Boolean).join(' · ')}</caption>
        <thead><tr><th scope="col">Seller</th><th scope="col">Item price</th><th scope="col">Shipping</th>
          <th scope="col">Landed or delivered cost</th><th scope="col">Net after fees and postage</th></tr></thead>
        <tbody>{group.offers.map(row => <tr key={`${row.recordUrl}-${row.recordLocator}`}>
          <th scope="row">{row.seller}{row.marketplace !== row.seller && <small>{row.marketplace}</small>}
            {(row.shippingOrigin || row.shipsFromCountry) && <small>Ships from {row.shippingOrigin || row.shipsFromCountry}</small>}
            {availabilityLabels[row.availability] && <small>{availabilityLabels[row.availability]}</small>}
            {row.alternativeBundle && <small>Different kit contents</small>}
          </th>
          <td><strong>{row.price}</strong><small>{row.packQuantity ? `${row.packQuantity} ${row.packQuantity === 1 ? 'item' : 'items'} per offer` : 'Pack size unpublished'}</small></td>
          <td><small>{row.shipping || row.shippingTerms || 'Shipping unpublished'}{row.shippingDestination && ` · ${row.shippingDestination}`}</small>
            <small>Checked {String(row.checkedAt || analysis.asOf || '').slice(0, 10)}</small>
            <EvidencePanel item={{status:'sourced', kind:'record', label:'Competitor listing', value:row.price,
              sourceName:row.marketplace, recordUrl:row.recordUrl, recordLocator:row.recordLocator, country:row.country,
              variant:row.variant, condition:row.condition, packSize:row.packQuantity, currency:row.currency,
              checkedAt:row.checkedAt, observationDate:row.observationDate, conditions:row.conditions, taxTreatment:row.taxTreatment}}>
              {verifiedURL(row.shippingRecordUrl) && <p><a href={verifiedURL(row.shippingRecordUrl)} target="_blank" rel="noreferrer">Open shipping record</a>
                {row.shippingRecordLocator && ` · ${row.shippingRecordLocator}`}</p>}
            </EvidencePanel></td>
          <td><OrderFigure item={row.landedRecord} empty="Full delivered price unconfirmed"/></td>
          <td><OrderFigure item={row.netRecord} empty={row.alternativeBundle ? 'Different kit' : 'No supported net projection'}/></td>
        </tr>)}</tbody>
      </table>
      {group.comparison && <p>{group.comparison}</p>}
    </div>)}
    {conflicts.length > 0 && <details><summary>Conflicting listing prices</summary><ul>
      {conflicts.map(row => <li key={`${row.recordUrl}-${row.recordLocator}`}>
        {row.seller} · {row.amounts.join(' / ')}{' '}
        {verifiedURL(row.recordUrl) && <a href={verifiedURL(row.recordUrl)} target="_blank" rel="noreferrer">View listing</a>}
      </li>)}
    </ul></details>}
  </details>
}
