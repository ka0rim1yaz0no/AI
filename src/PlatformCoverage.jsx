import React from 'react'
import {DocumentLink} from './EvidencePanel'

export default function PlatformCoverage({entries}) {
  if(!entries?.length)return null
  return <section aria-label="Marketplace reference directory">
    {entries.map(entry=><details className="ec-panel" key={entry.platform} open={entries.length===1||undefined}>
      <summary>{entry.platform} · {entry.status}</summary>
      {entry.references.map(ref=><div key={ref.id} className="ec-reference-row"><strong>{ref.title}</strong>
        <p>{ref.can_support}</p><p>{ref.limitations}</p>
        <small>Directory reviewed {ref.reviewed_on} · {ref.market} · <DocumentLink value={ref.url} label="Open reference"/></small>
      </div>)}</details>)}
  </section>
}
