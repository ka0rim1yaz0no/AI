import { useId, useState } from 'react'
import { ArrowRight, ChevronDown } from 'lucide-react'
import { EvidencePanel } from './EvidencePanel'
import { productMetricRows } from './productMetricSummary.js'
import './importDecision.css'

function ResaleScenario({direction, onScenario, busy}) {
  const id = useId()
  const [price, setPrice] = useState('')
  const [target, setTarget] = useState('')
  const currency = direction === 'US_CN' ? 'CNY' : 'USD'

  function submit(event) {
    event.preventDefault()
    if (busy || !event.currentTarget.checkValidity()) return
    onScenario({currency, price: Number(price).toFixed(2), target: target === '' ? '' : Number(target).toFixed(1)})
  }

  return <details className="import-decision-scenario">
    <summary>Try a resale price <ChevronDown size={15} aria-hidden="true"/></summary>
    <form className="import-decision-form" onSubmit={submit}>
      <div>
        <label htmlFor={id + '-price'}>Resale price per unit ({currency})</label>
        <input id={id + '-price'} type="number" min="0.01" max="100000000" step="0.01" inputMode="decimal"
          required value={price} onChange={event=>setPrice(event.target.value)}/>
      </div>
      <div>
        <label htmlFor={id + '-target'}>Target margin % <small>Optional</small></label>
        <input id={id + '-target'} type="number" min="0" max="99.9" step="0.1" inputMode="decimal"
          value={target} onChange={event=>setTarget(event.target.value)}/>
      </div>
      <button type="submit" className="chat-action" disabled={busy}>Calculate scenario <ArrowRight size={15} aria-hidden="true"/></button>
    </form>
  </details>
}

export default function ImportDecision({report,onScenario,busy=false,standalone=false}) {
  const decision = report.importDecision
  const heading = useId()
  if (!decision?.headline || report.economics) return null

  const recordedFigures = decision.figures || []
  const rows = (report.sections || []).flatMap(section=>section.items || []).filter(Boolean)
  const applicableRows = productMetricRows([...rows,...recordedFigures],report)
  const figures = recordedFigures.filter(figure=>applicableRows.includes(figure))
  const needsReview = figures.length !== recordedFigures.length
  const status = needsReview ? 'pending' : decision.status
  const headline = needsReview ? 'This import decision needs pricing for the selected product.' : decision.headline
  const nextStep = needsReview ? 'Recheck sources for the selected product and delivery address.' : decision.nextStep
  const checkpoints = needsReview ? [] : decision.checkpoints || []
  const Heading = standalone ? 'h2' : 'h3'
  return <section className="import-decision" data-status={status} aria-labelledby={heading}>
    <header className="import-decision-header">
      <Heading id={heading} className="import-decision-title">Import decision</Heading>
      <p>{headline}</p>
    </header>
    {figures.length > 0 && <ul className="import-decision-figures" aria-label="Decision figures">
      {figures.map(figure=><li key={figure.label}>
        <p className="import-decision-figure-label">{figure.label}</p>
        <strong>{figure.value}</strong>
        <EvidencePanel item={figure} ariaLabel={`View evidence for ${figure.label}`}/>
      </li>)}
    </ul>}
    {nextStep && <p className="import-decision-next"><b>What to verify next</b>{nextStep}</p>}
    {checkpoints.length > 0 && <details className="import-decision-checks">
      <summary>What the sources cover <ChevronDown size={15} aria-hidden="true"/></summary>
      <dl>{checkpoints.map(check=><div key={check.id}>
        <dt>{check.label}</dt><dd>{check.detail}</dd>
      </div>)}</dl>
    </details>}
    {onScenario && <ResaleScenario direction={report.direction} onScenario={onScenario} busy={busy}/>}
  </section>
}
