import {useState} from 'react'
import {aliExpressItem} from './MarketplacePrices.jsx'
import {RecordLink} from './RecordLink.jsx'

const MAX_NOTES = 5
const money = new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'})
const date = new Intl.DateTimeFormat('en',{dateStyle:'medium',timeStyle:'short'})

function readNotes(key) {
  try {
    const rows = JSON.parse(sessionStorage.getItem(key) || '[]')
    return Array.isArray(rows) ? rows : []
  } catch {
    return []
  }
}

function ListingNotes({storageKey}) {
  const [notes,setNotes] = useState(()=>readNotes(storageKey))
  const [error,setError] = useState('')

  function save(next) {
    setNotes(next)
    try { sessionStorage.setItem(storageKey,JSON.stringify(next)) } catch { /* Notes still work for this view. */ }
  }

  function add(event) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const url = aliExpressItem(data.get('url'))
    const title = String(data.get('title') || '').trim()
    const price = Number(data.get('price'))
    const conditions = String(data.get('conditions') || '').trim()
    if (!url) {setError('Enter a direct AliExpress item URL.');return}
    if (!title || !Number.isFinite(price) || price < .01 || price > 1_000_000) {
      setError('Enter the product title and its displayed USD item price.')
      return
    }
    const itemKey = new URL(url).pathname.replace(/\/$/,'').split('/').pop()
    const capturedAt = new Date().toISOString()
    save([{url,title,price,conditions,capturedAt,itemKey},
      ...notes.filter(note=>note.itemKey!==itemKey)].slice(0,MAX_NOTES))
    setError('')
    event.currentTarget.reset()
  }

  return <>
    {notes.length>0 && <ul className="product-data-offers" aria-label="Saved AliExpress listing prices">
      {notes.map(note=><li key={note.itemKey}>
        <div className="product-data-value-line"><strong>{money.format(note.price)}</strong>
          <RecordLink url={note.url}>{note.title}</RecordLink></div>
        <small className="product-data-note">Browser price note · <time dateTime={note.capturedAt}>{date.format(new Date(note.capturedAt))}</time></small>
        {note.conditions && <small className="product-data-note">{note.conditions}</small>}
        <button type="button" className="chat-action" aria-label={`Remove price note for ${note.title}`}
          onClick={()=>save(notes.filter(current=>current.itemKey!==note.itemKey))}>Remove</button>
      </li>)}
    </ul>}
    <details className="product-data-other">
      <summary>Record an AliExpress listing price</summary>
      <p className="product-data-note">Save a price you see on the item page. Notes stay in this browser tab and are for comparison only.</p>
      <form className="product-data-price-note" onSubmit={add}>
        <label>Direct item URL<input name="url" type="url" required maxLength={2500}/></label>
        <label>Product or variant<input name="title" required maxLength={180}/></label>
        <label>Displayed item price (USD)<input name="price" type="number" min="0.01" max="1000000" step="0.01" required/></label>
        <label>Price conditions <small>Optional</small><input name="conditions" maxLength={180} placeholder="For example, new-shopper price"/></label>
        {error && <p role="alert">{error}</p>}
        <button type="submit" className="chat-action">Save price note</button>
      </form>
    </details>
  </>
}

export default function AliExpressListingNotes({report,query}) {
  const key = 'aissistly.ali-listings.'+JSON.stringify([report.checkedAt,report.direction,query || report.title])
  return <ListingNotes key={key} storageKey={key}/>
}
