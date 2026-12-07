const names = {
  observed:'observed on the publisher’s page', cached:'previously checked', dated:'dated records', historical:'historical records',
  'date-unknown':'dates unconfirmed', stale:'need a fresh record', expired:'expired', future:'future-dated',
  'user-provided':'supplied by the user', calculated:'calculated from inputs', directory:'research starting points',
  unverified:'unverified', reference:'reference records',
}

export default function SourceQuality({report}) {
  const quality=report?.sourceQuality
  if (!quality?.recordCount) return null
  return <details className="source-quality"><summary>Source checks · {quality.recordCount} {quality.recordCount===1?'record':'records'}</summary>
    <ul>{Object.entries(quality.counts || {}).filter(([,count])=>count>0).map(([key,count])=><li key={key}>{count} {names[key] || key}</li>)}</ul>
    {quality.excludedInputs?.map(item=><p key={item.field}><strong>{item.field}</strong> · {item.label}. {item.detail}</p>)}
  </details>
}
