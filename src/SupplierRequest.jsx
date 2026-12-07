import React from 'react'
import {ChevronDown,Download,FileText} from 'lucide-react'

function requestText(product, quantity, assumed, destination) {
  const scope=quantity>0&&!assumed ? `${quantity} individual units` : 'your minimum order and available quantity tiers'
  return [
    `Please quote ${product} for delivery to ${destination}, covering ${scope}.`,
    'Identify the manufacturer, registered selling entity, production country, exact model, materials, specifications and units per pack. List substitutions separately.',
    'State the currency, unit or pack price, MOQ, tier boundaries, sample price, stock and production lead time.',
    'Specify the Incoterm and named place, each included charge, carton count, packed dimensions, gross weight and delivery estimate.',
    'Include the quote ID, issue date, validity period, payment terms, relevant certificates and any supplier audit report covering this site and model.',
  ].join('\n\n')
}

export default function SupplierRequest({report}) {
  const product=report.marketplaceResearch?.product
  if(!product || report.inputSources?.unitPrice || report.offerComparison?.records?.some(r=>r.basis==='Supplier quote'&&r.current&&!r.disputed))return null
  const text=requestText(product,report.economicInputs?.quantity,report.investmentContext?.quantityAssumed,
    report.direction==='US_CN'?'mainland China':'the United States')
  function download() {
    const url=URL.createObjectURL(new Blob([text],{type:'text/plain;charset=utf-8'}))
    const link=document.createElement('a')
    link.href=url
    link.download='AISSISTLY-supplier-request.txt'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(url),1000)
  }
  return <details className="ec-panel"><summary><FileText size={17}/>Supplier quotation brief<ChevronDown size={15}/></summary>
    {text.split('\n\n').map(line=><p key={line}>{line}</p>)}
    <div className="ec-actions"><button onClick={download}><Download size={15}/>Download request</button></div>
  </details>
}
