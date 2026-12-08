import {useEffect, useState} from 'react'
import {ArrowUpRight, Search} from 'lucide-react'
import {api} from './store.js'

export function recordDate(value) {
  if (!value) return ''
  const time = new Date(value)
  if (!Number.isFinite(time.getTime())) return ''
  return new Intl.DateTimeFormat('en', {year:'numeric', month:'short', day:'numeric', timeZone:'UTC'}).format(time)
}

export function oldRecord(value) {
  const time = Date.parse(value)
  return Number.isFinite(time) && Date.now() - time > 90 * 86400000
}

export function RecordLink({url, children}) {
  try {
    const link = new URL(url)
    if (['http:', 'https:'].includes(link.protocol) && !link.username && !link.password) {
      return <a href={link.href} target="_blank" rel="noopener noreferrer">{children}<ArrowUpRight size={13} aria-hidden="true"/></a>
    }
  } catch { /* Records without a public URL remain plain text. */ }
  return <span>{children}</span>
}

const recordsChecked = '2026-12-09'
const freightos = 'https://www.freightos.com/freight-resources/new-tariffs-could-spur-more-frontloading-december-1-2026-update/'
const chinaVat = 'https://m.mof.gov.cn/zcfb/202412/t20241225_3950494.htm'
const chinaPostal = 'https://pe.usps.com/text/imm/ce_009.htm'

const marketRecords = {
  CN_US: [
    {heading:'Duty and tax', records:[
      {title:'United States tariff classification', detail:'USITC published HTS Revision 24. Match the tariff line, manufacturing origin, Chapter 99 measures and entry date before using a rate for a product.', period:'Published', date:'2026-12-07', links:[['USITC revision notice','https://www.usitc.gov/documents/announcements/2026_hts_revision_24_harmonized_tariff_schedule']]},
    ]},
    {heading:'Shipping benchmarks', records:[
      {title:'Ocean freight to US ports', value:'About $7,500–$9,000 / 40 ft', detail:'The preceding week’s Asia–US index was about $7,500 to the West Coast and $9,000 to the East Coast. These regional ocean benchmarks exclude the shipment-specific cost of getting goods to the buyer.', period:'Weekly update', date:'2026-12-01',links:[['Freightos Baltic Index commentary',freightos]]},
      {title:'China to US air cargo',value:'$10.75 / kg',detail:'Freightos reported this air cargo benchmark for the preceding week. Parcel retail rates, duties and local delivery require separate records.',period:'Weekly update',date:'2026-12-01',links:[['Freightos Air Index commentary',freightos]]},
    ]},
    {heading:'Selling trends in the USA', records:[
      {title:'US online retail sales', value:'$347.3 billion',detail:'US Census estimated seasonally adjusted e-commerce sales in July–September 2026, up 1.6% (±0.4%) from the prior quarter. The series covers the whole US retail market.', period:'Quarter ended', date:'2026-09-30', links:[['US Census, release CB26-183, page 1','https://www.census.gov/retail/mrts/www/data/pdf/ec_current.pdf#page=1'],['FRED series ECOMSA, Q3 2026','https://fred.stlouisfed.org/series/ECOMSA']]},
    ]},
  ],
  US_CN: [
    {heading:'Duty and tax',records:[
      {title:'Import VAT in general trade', detail:'Article 14 applies the product’s VAT rate to the customs value plus import duty and consumption tax. Article 10 specifies rates by product and Article 38 sets the law’s effective date.',period:'Effective',date:'2026-01-01',links:[['China Ministry of Finance, VAT Law',chinaVat]]},
    ]},
    {heading:'Shipping benchmarks',records:[
      {title:'USPS small parcel to China', value:'$22.40–$66.70 / parcel', detail:'First-Class Package International retail price group 14. The lowest band covers up to 8 oz, the highest covers over 48 to 64 oz. Eligibility, package limits and customs charges apply.',period:'Effective',date:'2026-10-04',links:[['USPS Notice 123, international retail package table','https://pe.usps.com/text/dmm300/Notice123.htm#:~:text=First-Class%20Package%20International%20Service%20Price%20Groups'],['USPS China country conditions',chinaPostal]]},
      {title:'Priority Mail International',value:'6–10 business days', detail:'USPS publishes this service-wide transit estimate. Actual delivery depends on origin, destination and customs clearance.',period:'Service page checked',date:recordsChecked,links:[['USPS service standard','https://www.usps.com/international/priority-mail-international.htm'],['China country conditions',chinaPostal]]},
    ]},
    {heading:'Selling trends in China',records:[
      {title:'Online retail sales of goods',value:'+2.9% year on year',detail:'January–October 2026. Online food sales rose 15.3%, clothing rose 1.8% and daily necessities rose 0.1%. The series measures national category sales.',period:'Period ended',date:'2026-10-31',links:[['China National Bureau of Statistics, October retail release','https://www.stats.gov.cn/english/PressRelease/202611/t20261117_1965878.html']]},
    ]},
  ],
}

export function TradeLaneMarket({direction, onTrends}) {
  return <div className="tl-stack">
    <p className="tl-note">Reference records checked {recordDate(recordsChecked)}. Each figure has its own observation or effective date.</p>
    {marketRecords[direction].map(group=><section className="tl-panel" key={group.heading}>
      <h2>{group.heading}</h2>
      <dl className="tl-records">{group.records.map(item=><div key={item.title}>
        <dt>{item.title}</dt><dd>{item.value && <strong className="tl-measure">{item.value}</strong>}
          <p>{item.detail}</p><small>{item.period} {recordDate(item.date)}{oldRecord(item.date) && ' · Older than 90 days'}</small>
          <div className="tl-links">{item.links.map(([title, url])=><RecordLink key={url} url={url}>{title}</RecordLink>)}</div>
        </dd>
      </div>)}</dl>
    </section>)}
    <div><button type="button" className="tl-button" onClick={onTrends}>Research product trends <ArrowUpRight size={15}/></button></div>
  </div>
}

const checks = [
  'Order a sample of the exact variant and inspect the production quality.',
  'Verify the business license, legal name and payment beneficiary.',
  'Use platform escrow or tie the final payment to inspection.',
  'Match the model and intended use to the destination’s certification requirements.',
  'Check the brand’s trademarks and obtain permission for branded goods.',
]

function searchGroups(english, chinese, direction) {
  const e = encodeURIComponent(english.trim()), z = encodeURIComponent((chinese.trim() || english.trim()))
  const intoUS = direction === 'CN_US'
  return [
    [intoUS ? 'Buy in China' : 'Sell in China', [
      ['Alibaba', 'https://www.alibaba.com/trade/search?SearchText='+e],
      ['Made-in-China', 'https://www.made-in-china.com/productdirectory.do?word='+e],
      ['1688', 'https://s.1688.com/selloffer/offer_search.htm?keywords='+z+'&charset=utf8'],
      ['Taobao', 'https://s.taobao.com/search?q='+z],
      ['JD', 'https://search.jd.com/Search?enc=utf-8&keyword='+z],
    ]],
    [intoUS ? 'Sell in the USA' : 'Buy in the USA', [
      ['Amazon', 'https://www.amazon.com/s?k='+e],
      ['eBay sold items', 'https://www.ebay.com/sch/i.html?LH_Sold=1&LH_Complete=1&_nkw='+e],
      ['Walmart','https://www.walmart.com/search?q='+e],
    ]],
    ['Demand and duty',[
      ['Google Trends','https://trends.google.com/trends/explore?geo='+(intoUS?'US':'CN')+'&q='+(intoUS?e:z)],
      ['US HTS lookup','https://hts.usitc.gov/search?query='+e],
    ]],
  ]
}

export function TradeLaneSources({direction, product, audit}) {
  const [english,setEnglish] = useState(product || '')
  const [chinese,setChinese] = useState('')
  const [filter,setFilter] = useState('')
  const [directory,setDirectory] = useState({status:'loading',rows:[]})
  useEffect(()=>{
    const controller = new AbortController()
    setDirectory({status:'loading',rows:[]})
    const timer=setTimeout(()=>{
      api('/tradelane/sources?'+new URLSearchParams({q:filter.trim(),direction}), {signal:controller.signal}).then(data=>{
        if (!controller.signal.aborted) setDirectory({status:'ready',rows:data.sources || []})
      }).catch(error=>{
        if (!controller.signal.aborted) setDirectory({status:'error',rows:[],error:error.message})
      })
    },180)
    return ()=>{clearTimeout(timer);controller.abort()}
  },[filter,direction])
  return <div className="tl-stack">
    <section className="tl-panel"><h2>Find prices and demand</h2>
      <div className="tl-grid"><label className="tl-field">Product in English<input value={english} onChange={e=>setEnglish(e.target.value)} placeholder="e.g. Coffee press"/></label>
        <label className="tl-field">Chinese keyword (optional)<input value={chinese} onChange={e=>setChinese(e.target.value)} placeholder="e.g. 咖啡压滤器"/></label></div>
      <div className="tl-search-groups">{searchGroups(english,chinese,direction).map(([group,links])=><div key={group}><h3>{group}</h3><div className="tl-links">{links.map(([title,url])=><RecordLink key={title} url={url}>{title}</RecordLink>)}</div></div>)}</div>
    </section>
    <section className="tl-panel"><h2>Research directory</h2>
      <label className="tl-field">Search all five source files<span className="tl-search-box"><Search size={16}/><input value={filter} onChange={e=>setFilter(e.target.value)} placeholder="Publisher, marketplace or research topic"/></span></label>
      <p className="tl-note">Use these links to find the underlying record. Check the access terms before using a source.</p>
      {audit?.results && <details className="tl-checks"><summary>Directory access checks · {recordDate(audit.checkedAt)}</summary>
        <p>{audit.scope} An opened page confirms access only.</p>
        {audit.results.filter(row=>row.status!=='Page opened').length ? <ul>{audit.results.filter(row=>row.status!=='Page opened').map(row=><li key={row.id}>
          <RecordLink url={row.url}>{row.title}</RecordLink><small> · {row.status}</small>
        </li>)}</ul> : <p>All checked pages opened.</p>}
      </details>}
      {directory.status==='loading' && <p role="status">Searching the directory…</p>}
      {directory.status==='error' && <p role="alert" className="tl-warning">{directory.error}</p>}
      {directory.status==='ready' && (directory.rows.length ? <ul className="tl-directory">{directory.rows.map(row=><li key={row.id}>
        <RecordLink url={row.url}>{row.title}</RecordLink>
        <small>{[row.role,row.topic,row.market].filter(Boolean).join(' · ')}</small>
        <p>{[row.access,row.policy,row.limitation].filter(Boolean).join(' ')}</p>
        {row.reviewedOn && <small>Directory review {recordDate(row.reviewedOn)}{oldRecord(row.reviewedOn) && ' · Older than 90 days'}</small>}
      </li>)}</ul> : <p>No matching references. Try a broader search term.</p>)}
    </section>
    <section className="tl-panel"><h2>Before you pay a supplier</h2><ul className="tl-checklist">{checks.map(check=><li key={check}><label><input type="checkbox"/>{check}</label></li>)}</ul></section>
  </div>
}
