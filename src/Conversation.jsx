import { ArrowUpRight, ChevronDown, FileText, Globe2, LoaderCircle, RefreshCw } from 'lucide-react'
import WebsiteEvidence from './WebsiteEvidence'
import { EvidencePanel, chinaCheckTime, verifiedURL } from './EvidencePanel'
import SourceQuality from './SourceQuality'
import ProductDataTable, {PricePreview} from './ProductDataTable'
import ImportDecision from './ImportDecision'
import OfferComparison from './OfferComparison'
import CompetitorAnalysis from './CompetitorAnalysis'
import PlatformCoverage from './PlatformCoverage'
import ProductSourcing from './ProductSourcing'
import MarketplacePrices, {MarketplacePriceLookup} from './MarketplacePrices'
import {turnPriceSearch, useMarketplacePrices} from './marketplacePriceState.js'
import {marketAnswer} from './retailSample.js'

function Inline({text}) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part,i)=>{
    if(part.startsWith('**')&&part.endsWith('**'))return <strong key={i}>{part.slice(2,-2)}</strong>
    if(part.startsWith('`')&&part.endsWith('`'))return <code key={i}>{part.slice(1,-1)}</code>
    return part
  })
}
function Answer({value}) {
  return <div className="chat-answer">{String(value||'').trim().split(/\n\s*\n/).map((block,i)=><div key={i}>{block.split('\n').map((line,j)=>{
    if(/^#{1,4}\s/.test(line))return <h3 key={j}><Inline text={line.replace(/^#+\s*/,'')}/></h3>
    if(/^\s*[-*]\s/.test(line))return <div className="answer-bullet" key={j}><span>•</span><p><Inline text={line.replace(/^\s*[-*]\s/,'')}/></p></div>
    return <p key={j}><Inline text={line}/></p>
  })}</div>)}</div>
}
const textValue = value => typeof value === 'string' ? value.trim() : ''

export function legacyCategoryPlaceholder(report) {
  if (report.categoryShortlist || report.investmentContext?.selected == null) return ''
  const context = report.investmentContext
  const name = textValue(context.candidates?.[context.selected]?.name) || textValue(report.productOverview?.name) || textValue(report.description)
  return /(?:\bcategory|品类|类目)[.。!！]?$/iu.test(name) ? name : ''
}

export function selectedProductOverview(report) {
  const context = report.investmentContext
  if (report.categoryShortlist || context?.selected == null || legacyCategoryPlaceholder(report)) return null
  const candidate = context.candidates?.[context.selected]
  return {
    name: textValue(report.productOverview?.name) || textValue(candidate?.name) || textValue(report.description),
    assessment: textValue(report.productOverview?.assessment),
    recordUrl: verifiedURL(report.productOverview?.recordUrl || candidate?.productUrl || candidate?.recordUrl),
    sourceName: textValue(report.productOverview?.sourceName),
  }
}

export function ProductSourceLink({overview}) {
  if (!overview.recordUrl) return null
  return <a className="product-overview-source" href={overview.recordUrl} target="_blank" rel="noreferrer"
    aria-label={overview.sourceName ? `View source from ${overview.sourceName}` : undefined}>View source <ArrowUpRight size={13} aria-hidden="true"/></a>
}

function ProductIntro({overview,direction}) {
  const route = direction === 'US_CN' ? 'USA → China' : direction === 'CN_US' ? 'China → USA' : ''
  return <header className="chat-product-overview">
    {overview.name && <h2>{overview.name}</h2>}
    {overview.assessment ? <p><Inline text={overview.assessment}/></p> : route && <p>{route}</p>}
    <ProductSourceLink overview={overview}/>
  </header>
}

export function ProductComparison({reports}) {
  return <section aria-label="Product comparison" className="product-shortlist">
    {reports.map(report=>{
      const overview = selectedProductOverview(report)
      return <details key={report.title} className="product-shortlist-alternatives" open>
        <summary>{overview?.name || report.title}<ChevronDown size={15} aria-hidden="true"/></summary>
        {overview?.assessment && <p>{overview.assessment}</p>}
        <MarketplacePriceLookup search={report.priceSearch} report={report}>
        <MarketplacePrices/>
        <ProductDataTable report={report}/>
        </MarketplacePriceLookup>
        <CompetitorAnalysis analysis={report.competitorAnalysis} product={overview?.name || report.title}
          expanded={report.competitorAnalysis?.sellerCount > 0} attempts={report.productEvidence?.attempts}/>
      </details>
    })}
  </section>
}

function ShortlistProduct({entry,Heading,onEstimate,busy,featured=false}) {
  const {candidate,index} = entry
  const name = textValue(candidate.name)
  const reason = textValue(candidate.reason)
  const caution = textValue(candidate.caution)
  const listing = verifiedURL(candidate.productUrl)
  const observation = candidate.observedPrice
  const priceSource = verifiedURL(observation?.recordUrl || observation?.sourceUrl) || listing
  const price = priceSource && (textValue(observation?.value) || textValue(observation))
  const date = textValue(observation?.observationDate || observation?.checkedAt).slice(0,10)
  const perSet = Number(observation?.packQuantity || candidate.packQuantity) > 1
  const priceLabel = observation?.priceRole === 'merchant-retail-ask' && !perSet ? 'Seller’s one-piece asking price' : 'Seller’s published price'
  const dispatch = candidate.dispatchTerms
  const dispatchSource = verifiedURL(dispatch?.recordUrl)
  const delivered = candidate.deliveredCost
  const beforeDuty = candidate.beforeDutySubtotal
  const shipping = candidate.internationalDelivery
  const availability = observation?.availabilityStatus === 'reported-available'
  const minimum = textValue(candidate.minimumOrder?.value)
  const profit = candidate.profitScreen
  const showListing = listing && (!price || listing !== priceSource)
  return <>
    <Heading className={featured ? 'product-shortlist-lead-title' : 'product-shortlist-item-title'}>{name}</Heading>
    {reason && <p><Inline text={reason}/></p>}
    {price && <div className="product-shortlist-price">
      <p><a href={priceSource} target="_blank" rel="noreferrer">{priceLabel} <b>{price}</b> <ArrowUpRight size={13} aria-hidden="true"/></a>
        {date && <> · <time dateTime={date}>{date}</time></>}</p>
      <EvidencePanel item={observation}/>
    </div>}
    {delivered?.value && verifiedURL(delivered.recordUrl) && <div className="product-shortlist-note">
      <p><b>{delivered.value}</b> delivered to {textValue(delivered.destinationRegion)}
        {shipping?.value && <> · {shipping.value} international shipping</>} · Import charges included</p>
      <EvidencePanel item={delivered}/>
    </div>}
    {!delivered && beforeDuty?.value && verifiedURL(beforeDuty.recordUrl) && <div className="product-shortlist-note">
      <p><b>{beforeDuty.value}</b> for goods and published shipping. Import charges are separate.</p>
      <EvidencePanel item={beforeDuty}/>
    </div>}
    {(availability || minimum || dispatchSource) && <p className="product-shortlist-note">
      {[availability && (observation.purchaseVariantVerified ? 'Seller reports in stock' : 'Seller reports model in stock'),
        minimum && `Minimum ${minimum}`].filter(Boolean).join(' · ')}
      {dispatchSource && <>
        {(availability || minimum) && ' · '}
        <a href={dispatchSource} target="_blank" rel="noreferrer">Seller’s dispatch and import terms <ArrowUpRight size={13} aria-hidden="true"/></a>
      </>}
    </p>}
    {caution && <p className="product-shortlist-note"><Inline text={caution}/></p>}
    {profit?.figures?.length > 0 && <ul className="product-shortlist-profit">
      {profit.figures.map(figure=><li key={figure.label}>
        <p>{figure.label} <strong>{figure.value}</strong></p>
        <EvidencePanel item={figure} ariaLabel={`View evidence for ${figure.label}`}/>
      </li>)}
    </ul>}
    {profit?.status === 'supported-positive' && profit.marginPercent &&
      <p className="product-shortlist-note">Modeled contribution margin <strong>{profit.marginPercent}%</strong></p>}
    {profit?.blocker && <p className="product-shortlist-note">{profit.blocker}</p>}
    {(onEstimate || showListing) && <div className="product-shortlist-actions">
      {onEstimate && <button type="button" className={featured ? 'chat-action product-shortlist-primary' : 'chat-action'}
        disabled={busy} aria-label={`Estimate cost and profit for ${name}`} onClick={()=>onEstimate(index+1)}>
        {featured ? 'Check landed cost and profit' : 'Estimate cost and profit'} <ArrowUpRight size={13} aria-hidden="true"/>
      </button>}
      {showListing && <a href={listing} target="_blank" rel="noreferrer">Open product listing <ArrowUpRight size={13} aria-hidden="true"/></a>}
    </div>}
  </>
}

export function ProductShortlist({report,onEstimate,busy,standalone=false}) {
  const shortlist = report.categoryShortlist
  const qualified = new Set(shortlist.qualifiedIndices || [])
  const candidates = (report.productCandidates || []).map((candidate,index)=>({candidate,index}))
    .filter(({candidate,index})=>textValue(candidate?.name) && (!shortlist.strictProfit || qualified.has(index)))
  const recommendedIndex = report.categoryShortlist.recommendedIndex
  const feature = report.categoryShortlist.featuredIndex ?? recommendedIndex
  const lead = candidates.find(({index})=>index === feature) || candidates[0]
  const heading = textValue(report.categoryShortlist.label) || 'Product shortlist'
  const Heading = standalone ? 'h1' : 'h2'
  if (!lead) return <section className="product-shortlist" aria-label={heading}>
    <Heading>{heading}</Heading>
    {report.answer && <Answer value={report.answer}/>}
  </section>

  const alternatives = candidates.filter(({index})=>index !== lead.index)
  const ItemHeading = standalone ? 'h2' : 'h3'
  const guidance = textValue(report.categoryShortlist.guidance)
  const approved = lead.index === recommendedIndex && lead.candidate.profitScreen?.status === 'supported-positive'
  const profitSummary = textValue(report.categoryShortlist.profitSummary) ||
    'This saved shortlist is a starting point. Check the costs and resale evidence before using it to make a purchase.'
  const showGuidance = approved || shortlist.hasComparison || shortlist.unitPriceCap || shortlist.overBudget ||
    Boolean(report.investmentContext?.fields?.budget)
  const overBudget = report.categoryShortlist.overBudget
  const multipleCategories = textValue(report.categoryShortlist.category).includes(' + ')
  const comparisons = report.sections?.find(section=>section.title === 'Seven-day seller asking price comparison')?.items || []
  return <section className="product-shortlist" aria-label={approved ? 'Product recommendation' : overBudget ? 'Closest priced option' : 'Products to investigate'}>
    <article className="product-shortlist-lead">
      <ShortlistProduct entry={lead} Heading={Heading} onEstimate={onEstimate} busy={busy} featured/>
      <p className="product-shortlist-profit-summary">{profitSummary}</p>
      {showGuidance && guidance && <Answer value={guidance}/>}
    </article>
    {alternatives.length > 0 && <details className="product-shortlist-alternatives" open={multipleCategories || undefined}>
      <summary>Other products to compare <ChevronDown size={15} aria-hidden="true"/></summary>
      <ul className="product-shortlist-list">
        {alternatives.map(entry=><li key={entry.index}>
          <ShortlistProduct entry={entry} Heading={ItemHeading} onEstimate={onEstimate} busy={busy}/>
        </li>)}
      </ul>
    </details>}
    {comparisons.length > 0 && <div className="product-shortlist-note">
      {comparisons.map(row=><EvidencePanel key={row.label} item={row} label={`View price history evidence for ${row.variant || row.label}`}/>)}
    </div>}
  </section>
}

function Sources({items=[]}) {
  const seen=new Set()
  const sources=[]
  for(const source of items){
    if(!/^https?:\/\//i.test(source.url)||seen.has(source.url))continue
    sources.push(source)
    seen.add(source.url)
  }
  if(!sources.length)return null
  return <details className="chat-sources"><summary><Globe2 size={13}/>{sources.length} {sources.length===1?'source':'sources'}</summary><ul>{sources.map((s,i)=><li key={i}><a href={s.url} target="_blank" rel="noreferrer">{s.title||new URL(s.url).hostname}</a>{s.checkedAt&&<small>{s.evidenceRole==='guidance'?'Research guidance · ':''}{s.previousVersion?'Earlier check':'Checked'} {s.chartRecord?chinaCheckTime(s.checkedAt):s.checkedAt.slice(0,10)}</small>}</li>)}</ul></details>
}
function TrendAnswer({report,onEstimate,busy}) {
  const scan=report.trendRoundup
  if(scan.policyVersion!=='publisher-today-v1'){
    return <div className="chat-answer"><p>Archived chart check from {scan.date}. Choose <strong>Recheck sources</strong> to verify products using publisher records dated today.</p></div>
  }
  const pairs=scan.records.map((rank,i)=>({rank,number:i+1,row:report.sections[i]?.items?.[0],other:report.sections[i]?.items?.slice(1)||[]})).filter(item=>item.row)
  const current=pairs.filter(({rank})=>['today','recent','rolling'].includes(rank.timing))
  const groups=new Map()
  const products=new Set()
  for(const item of current){
    const category=item.rank.department||item.rank.category
    if(!groups.has(category))groups.set(category,[])
    groups.get(category).push(item)
    products.add(item.rank.product.normalize('NFKC').trim().toLowerCase())
  }
  const supporting=pairs.filter(item=>!current.includes(item))
  function entry({rank,row,other,number}) {
    const published=rank.periodEnd||rank.observationDate
    const update=rank.chartUpdatedAt
    const publishedLabel=update?('Publisher updated '+(/[zZ]$|[+-]\d\d:\d\d$/.test(update)?chinaCheckTime(update):update)):(published?'Publisher date '+published:'')
    const retailer=({'天猫':'Tmall','淘宝':'Taobao','京东自营':'JD Retail','京东商城':'JD'})[rank.retailer]||rank.retailer
    const figures=other.filter(item=>item.label===rank.signal||item.label==='Displayed consumer offer')
    const itemType=rank.itemType?.matchedText==='凡士林'?null:rank.itemType
    return <li className="trend-item" key={rank.id} data-chart-id={rank.id}>
      <div className="trend-product">
        <span className="trend-placement" aria-label={'Chart rank '+rank.rank}>#{rank.rank}</span>
        <div><small>{rank.marketplace||retailer||rank.platform} · {rank.platform} · {rank.category}</small>
          {itemType?.label&&<span className="trend-type">Category match · {itemType.label}</span>}<strong>{rank.product}</strong>
          <p className="trend-measure">{rank.signal||rank.metric}</p>
          {(rank.displayPrice||rank.shop)&&<p className="trend-offer">{rank.displayPrice&&<>Displayed offer <b>{rank.displayPrice}</b> · {rank.offerCondition}</>}{rank.displayPrice&&rank.shop&&' · '}{rank.shop&&<>Shop: {rank.shop}</>}</p>}
          <p className="trend-date">{publishedLabel||'Publisher date unconfirmed'} · {rank.period||'Window unpublished'}</p>
        </div>
      </div>
      {rank.marketplace&&verifiedURL(rank.productUrl)&&rank.productUrl!==rank.chartUrl&&<a href={verifiedURL(rank.productUrl)} target="_blank" rel="noreferrer">Open product listing <ArrowUpRight size={12}/></a>}
      <div className="trend-evidence-actions"><EvidencePanel item={row}/>
      {figures.map(item=><EvidencePanel key={item.recordLocator} item={item} label={item.label===rank.signal?'View sales evidence':'View price evidence'}/>)}
      <details className="trend-method"><summary>Measurement details</summary>
        <p className="trend-detail">#{rank.rank} · {rank.metric}. Checked {chinaCheckTime(rank.checkedAt)}. {rank.detail}</p>
        {rank.priceTerms&&<p className="trend-detail">{rank.priceTerms}</p>}
        {itemType&&verifiedURL(itemType.url)&&<p className="trend-detail">The title contains {itemType.matchedText}. <a href={itemType.url} target="_blank" rel="noreferrer">Bilingual category reference</a></p>}
        {other.filter(item=>!figures.includes(item)).map(item=><EvidencePanel key={item.recordLocator} item={item} label={'View evidence · '+item.label}/>)}
      </details></div>
      {scan.scope?.retailScope&&onEstimate&&<button className="trend-estimate" disabled={busy} onClick={()=>onEstimate(number)}>Estimate import cost and profit <ArrowUpRight size={12}/></button>}
    </li>
  }
  const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
  return <div className="chat-answer trend-roundup">{today!==scan.date&&<p><strong>Saved result for {scan.date}.</strong> Recheck sources for {today} in China.</p>}
    {groups.size>0&&<header className="trend-heading"><h3>China product shortlist</h3><p>{products.size} distinct {products.size===1?'product':'products'} · {groups.size} {groups.size===1?'category':'categories'} · {scan.date} China time</p></header>}
    <p className="trend-summary">{scan.summary}</p>
    {[...groups].map(([category,items])=><section className="trend-category" aria-label={category} key={category}>
      <h4>{category}</h4>
      <ul className="trend-list">{items.slice(0,3).map(entry)}</ul>
      {items.length>3&&<details className="trend-support trend-more"><summary>Show {items.length-3} more in {category}</summary><ul className="trend-list">{items.slice(3).map(entry)}</ul></details>}
    </section>)}
    {scan.coverageNote&&<p>{scan.coverageNote}</p>}
    {groups.size>0&&<details className="trend-support trend-import"><summary>What to verify before importing</summary><dl>
      <dt>Buying cost</dt><dd>Get the supplier’s dated quote for this variant, order quantity, currency and shipping terms.</dd>
      <dt>Landed cost and margin</dt><dd>Confirm packed dimensions, freight, tariff classification and selling fees. The retail chart alone cannot settle profitability.</dd>
      <dt>Import eligibility</dt><dd>Verify the exact model, materials, origin and destination requirements. A shop name identifies the storefront only.</dd>
    </dl></details>}
    {supporting.length>0&&<details className="trend-support" open={!current.length || undefined}><summary>Supporting charts · {supporting.length}</summary>
      <p>These records have an earlier or unconfirmed measurement date.</p><ul className="trend-list">{supporting.map(entry)}</ul></details>}
    {scan.searchedCategories?.length>0&&<details className="trend-support"><summary>Categories searched · {scan.searchedCategories.length}</summary><p>{scan.searchedCategories.join(' · ')}</p></details>}
    {scan.unavailable?.length>0&&<details className="trend-support"><summary>Charts without a verified match · {scan.unavailable.length}</summary><ul>{scan.unavailable.map(r=><li key={r.id||r.url+r.category}><a href={r.url} target="_blank" rel="noreferrer">{r.marketplaces?.length?r.marketplaces.join(' / ')+' · ':''}{r.platform} · {r.category}</a></li>)}</ul></details>}
  </div>
}
function unbackedMarketClaim(report){
  return report.kind==='general'&&!report.verification&&!report.sources?.some(s=>s.evidenceRole==='record')&&
    /(?:newest (?:product|launch)|top[- ]selling (?:product|phone)|(?:number (?:one|1)|#1) (?:seller|product)|newest product launch|top[ -]ranked product)/i.test(report.answer||'')&&
    /(?:appears to be|currently available for sale|is (?:the|a) |\.\s*as of|i.ve just checked|the listing was created)/i.test(report.answer||'')
}
function SavedAnswer({report}) {
  const {result,display}=useMarketplacePrices()
  const rank=report.chinaTrend
  if(unbackedMarketClaim(report)){
    return <div className="chat-answer"><strong>Pending verification</strong><p>This saved market claim has no dated source record. Recheck the original question to look for current evidence.</p></div>
  }
  if((report.marketplace?.platform==='eBay'&&report.marketplace.modes?.includes('newest')&&!report.marketplace.currentDay) ||
     (report.launchSearch&&!report.launchResearch)){
    return <div className="chat-answer"><p>This saved search predates today’s source checks. Choose <strong>Recheck sources</strong> to look up current listings and manufacturer announcements.</p></div>
  }
  if(rank && rank.measurementStatus!=='today'){
    return <div className="chat-answer"><p><strong>Today’s rank is pending verification.</strong> Recheck this saved chart for a publisher measurement period ending today.</p></div>
  }
  const market=report.marketplace
  const day=market?.currentDay || rank?.periodEnd || (report.launchResearch?.todayOnly?report.launchResearch.to:null)
  const zone=market?.marketTimeZone || report.launchResearch?.timezone || 'Asia/Shanghai'
  const archived=day&&day!==new Intl.DateTimeFormat('sv-SE',{timeZone:zone}).format(new Date())
  return <>{archived&&<p><strong>Saved observation for {day}.</strong> Recheck sources for a current result.</p>}<Answer value={marketAnswer(report,result,display) || report.decision?.reason}/></>
}
function EbayCategoryAnswer({report,onEstimate,onCategory,busy}) {
  const {categoryRanking:scan,highlights=[],language}=report.marketplace
  const zh=language==='zh'
  const clock=new Intl.DateTimeFormat(zh?'zh-CN':undefined,{year:'numeric',month:'short',day:'numeric',hour:'numeric',minute:'2-digit',timeZoneName:'short'})
  if(!scan.records?.length || !scan.intro)return report.marketplace.listingSample
    ? <Answer value={[scan.intro,scan.scopeNote].filter(Boolean).join('\n\n')}/>
    : <SavedAnswer report={report}/>
  const broad=scan.options?.length>1
  const otherCategories=(scan.options||[]).filter(category=>!scan.records.some(row=>row.category===category))
  const note=scan.scopeNote??scan.note
  function categoryLink(category){
    return <button type="button" className="ebay-category-link" disabled={busy} aria-label={zh?'查看 '+category:'Explore '+category} onClick={()=>onCategory(category)}>{category}</button>
  }
  return <div className="chat-answer ebay-ranks">
    <p>{scan.intro}</p>
    <ul aria-label={zh?'eBay 分类榜单':'eBay category results'}>{scan.records.map(record=>{
      const ranked=record.rankType==='publisher-rank' && Number(record.rank)>0
      const stamp=Date.parse(record.checkedAt)
      const product=verifiedURL(record.productUrl)
      const chart=verifiedURL(record.chartUrl)
      const evidence=highlights.find(item=>item.recordLocator===record.recordLocator && (item.recordUrl===record.chartUrl || item.source===record.chartUrl))
      const candidate=(report.productCandidates||[]).findIndex(item=>item.name===record.product && (item.productUrl===record.productUrl || item.recordUrl===record.chartUrl))
      return <li key={[record.chartUrl,record.recordLocator,record.productUrl].join('|')}>
        <div className="ebay-rank-scope">{broad?categoryLink(record.category):<span>{record.category}</span>}{ranked && <b>#{record.rank}</b>}</div>
        <strong className="ebay-rank-name">{product?<a href={product} target="_blank" rel="noreferrer">{record.product} <ArrowUpRight size={13}/></a>:record.product}</strong>
        <p className="ebay-rank-time">{!ranked && (zh?'榜单展示顺序 · ':'Bestselling display order · ')}
          {Number.isFinite(stamp) && <time dateTime={record.checkedAt}>{zh?'核查时间 ':'Checked '}{clock.format(stamp)}</time>}</p>
        <div className="ebay-rank-links">
          {chart && <a href={chart} target="_blank" rel="noreferrer">{zh?'查看 eBay 榜单':'Open eBay chart'} <ArrowUpRight size={12}/></a>}
          {evidence && <EvidencePanel item={evidence} label={zh?'查看依据':'View evidence'}/>}
          {candidate!==-1 && <button type="button" className="chat-action" disabled={busy} onClick={()=>onEstimate(candidate+1)}>{zh?'估算进口成本和利润':'Estimate cost and profit'}</button>}
        </div>
      </li>
    })}</ul>
    {note&&<p>{note}</p>}
    {otherCategories.length>0&&<details className="trend-support"><summary>{zh?'其他已查询类目':'Other categories checked'}</summary><ul>{otherCategories.map(category=><li key={category}>{categoryLink(category)}</li>)}</ul></details>}
  </div>
}
function EbayListingSample({sample,zh,busy,onEstimate}){
  return <div className="ebay-ranks">
    <p>{sample.summary}</p>
    <ul aria-label={zh?'eBay 刊登样本':'eBay listing sample'}>{sample.items.map(item=>{
      const link=verifiedURL(item.productUrl)
      return <li key={item.itemId}>
        <div className="ebay-rank-scope">{item.category}</div>
        <strong className="ebay-rank-name">{link?<a href={link} target="_blank" rel="noreferrer">{item.product} <ArrowUpRight size={13}/></a>:item.product}</strong>
        <p className="ebay-rank-time">{zh?'核查日期 ':'Checked '}{item.evidence[0]?.observationDate} {zh?'太平洋时间':'Pacific'}</p>
        {item.evidence.map(row=><div className="ebay-rank-links" key={row.recordLocator}>
          <span>{row.label} · <strong>{row.value}</strong></span><EvidencePanel item={row}/>
        </div>)}
        {item.price==null && <p>{zh?'标价未核实。':'Asking price unavailable.'}</p>}
        {!item.shipping && <p>{zh?'配送费用待核实。':'Buyer shipping quote unavailable.'}</p>}
        {item.sales.count==null&&!item.sales.conflicts?.length&&<p>{zh?'未公布预估销量。':'Estimated units sold unavailable.'}</p>}
        <button type="button" className="chat-action" disabled={busy} onClick={()=>onEstimate(item.number)}>{zh?'估算进口成本和利润':'Estimate cost and profit'}</button>
      </li>
    })}</ul>
    <p>{sample.note}</p>
  </div>
}
function MarketplaceEvidence({market,busy,onEstimate}){
  function sourceLabel(source){
    const href=verifiedURL(source.url)
    if(!href)return source.publisher||'Source'
    const url=new URL(href)
    if(url.hostname.endsWith('ebay.com')){
      const cat=url.pathname.match(/^\/sch\/(\d+)\//)?.[1]
      const name=source.category||({'9355':'Mobile phones','220':'Toys & Hobbies','11700':'Home & Garden','11450':'Clothing, Shoes & Accessories','888':'Sporting Goods','26395':'Health & Beauty','267':'Books & Magazines','1281':'Pet Supplies','293':'Consumer Electronics'})[cat]||cat
      if(url.searchParams.get('_sop')==='10')return 'eBay newly listed · '+(url.searchParams.get('_nkw')||name||'All categories')
      const id=url.pathname.match(/\/itm\/(?:[^/]+\/)?(\d+)\/?$/)?.[1]
      if(id)return 'eBay item '+id
    }
    return source.publisher||url.hostname
  }
  const searches=(market.attempts||[]).filter(s=>verifiedURL(s.url)&&new URL(s.url).searchParams.get('_sop')==='10')
  return <>
    {market.listingSample&&<EbayListingSample sample={market.listingSample} zh={market.language==='zh'} busy={busy} onEstimate={onEstimate}/>}
    {!market.listingSample&&!(market.categoryRanking?.intro&&market.categoryRanking.records?.length>0)&&market.highlights?.map((row,i)=><div className="web-fact" key={row.recordLocator||i}><small>{row.label}</small><strong>{String(row.value)}</strong><EvidencePanel item={row}/></div>)}
    {market.status==='pending'&&searches.length>0&&<p>{searches.slice(0,3).map((s,i)=><span key={s.url}>{i>0?' · ':''}<a href={verifiedURL(s.url)} target="_blank" rel="noreferrer">{sourceLabel(s)}</a></span>)}</p>}
    {market.attempts?.length>0&&<details className="trend-support"><summary>Sources checked · {market.attempts.length}</summary><ul>{market.attempts.map((source,i)=><li key={i}>
      {verifiedURL(source.url)?<a href={verifiedURL(source.url)} target="_blank" rel="noreferrer">{sourceLabel(source)}</a>:source.publisher}
      {(source.reason||source.status)&&' · '+(source.reason||source.status)}</li>)}</ul></details>}
  </>
}
function InvestmentEvidence({report}) {
  const groups=(report.sections||[]).filter(group=>group.items?.length)
  const checks=[...(report.productEvidence?.attempts||[]),...(report.costSourceChecks||[])]
  if(!groups.length && !checks.length)return null
  return <div className="investment-evidence">
    {groups.map(group=><details key={group.title} className="trend-support">
      <summary>{group.title} · {group.items.length}</summary>
      {group.items.map((row,index)=><div className="web-fact" key={row.recordLocator+'-'+index}>
        <small>{row.label}</small><strong>{String(row.value??'')}</strong>
        <EvidencePanel item={row}/>
      </div>)}
    </details>)}
    {checks.length>0&&<details className="trend-support"><summary>Source checks · {checks.length}</summary>
      <ul>{checks.map((check,index)=><li key={index}>
        {verifiedURL(check.url)?<a href={verifiedURL(check.url)} target="_blank" rel="noreferrer">{check.sourceName}</a>:check.sourceName}
        {' · '+(check.reason||check.status)}
      </li>)}</ul>
    </details>}
  </div>
}
function ResearchActions({turn,onReport,onEvidence,onRecheck,busy}) {
  const result=turn.result
  const focused = result.productQueryScope
  const category = result.categoryShortlist || legacyCategoryPlaceholder(result)
  const openCheck=result.referenceTopics?.length ? result.referenceChecks?.find(check=>['Manual check','Unavailable'].includes(check.status)) : null
  const supplierSearch=verifiedURL(result.referenceChecks?.find(check=>check.id==='mic_supplier_discovery')?.url)
  return <div className="answer-actions">
    {result.kind!=='general'&&!category&&<button className="chat-action" onClick={()=>onReport(turn)}>Open product report<ArrowUpRight size={14}/></button>}
      {!focused && supplierSearch?.startsWith('https://www.made-in-china.com/') && <a className="chat-action" href={supplierSearch} target="_blank" rel="noreferrer">Find suppliers on Made-in-China<ArrowUpRight size={14}/></a>}
      {(result.offerComparison || result.marketplaceResearch?.route==='made-in-china') && <a className="chat-action" download href="/AISSISTLY-offer-template.csv"><FileText size={14}/>Download offer template</a>}
      {(unbackedMarketClaim(result) || result.investmentContext?.selected!=null || result.referenceTopics?.length>0 || result.trendRoundup || result.chinaTrend || result.pendingChart || result.launchSearch || result.marketplace?.modes?.length || result.websiteScan || result.sources?.some(s=>s.evidenceRole==='record')) && <button className="chat-action" disabled={busy} onClick={()=>onRecheck(turn)}><RefreshCw size={14}/>Recheck sources</button>}
    {(!focused || focused.metric === 'completed') && openCheck && <button className="chat-action" onClick={()=>onEvidence(turn,openCheck)}><FileText size={14}/>Add a source record</button>}
    {!focused && <Sources items={result.sources}/>}
  </div>
}
export default function Conversation({turns,queue,onReport,onRetry,onEvidence,onScanMore,onRecheck,onCompare,onEstimate,onScenario,onCategory,onChinaProducts,busy}) {
  return <section className="conversation" aria-label="Conversation"><h1>Analyst chat</h1>
    {turns.map(turn=>{
      const overview = turn.result && selectedProductOverview(turn.result)
      const legacyCategory = turn.result && legacyCategoryPlaceholder(turn.result)
      const showProductData = Boolean(overview)
      const search = turnPriceSearch(turn.priceSearch,turn.result,turn.direction,turn.jobId)
      const focused = Boolean(turn.result?.productQueryScope)
      const showComparisonFirst = !focused && (turn.result?.competitorRequested ||
        turn.result?.competitorAnalysis?.currencyGroups?.some(group=>group.offers.some(offer=>offer.landedRecord)))
      const comparison = overview && <CompetitorAnalysis analysis={turn.result.competitorAnalysis} product={overview.name}
        expanded={showComparisonFirst || turn.result.competitorAnalysis?.sellerCount > 0}
        attempts={turn.result.productEvidence?.attempts} busy={busy} onRecheck={onCompare && (()=>onCompare(turn))}/>
      return <article key={turn.id} className="chat-turn" aria-label="Conversation turn">
      <div className="user-message">{turn.attachment&&<div className="chat-file">{turn.attachment.data?<img alt={turn.attachment.name||'Uploaded photo'} src={turn.attachment.data}/>:<><FileText size={16}/>{turn.attachment.name}</>}</div>}{turn.query&&<p>{turn.query}</p>}</div>
      <div className="assistant-message"><img className="chat-avatar" src="/AISSISTLY.svg" alt=""/><div className="answer-body"><strong className="speaker">AI/SSISTLY</strong>
        <MarketplacePriceLookup search={search} report={turn.result}
          eager={!turn.error && (turn===turns[turns.length-1] || Boolean(turn.priceSearch && !turn.result))}>
        <MarketplacePrices/>
        {search&&!showProductData&&<PricePreview search={search}/>}
        {turn.error?<div role="alert"><p>{turn.error}</p><button className="chat-action" onClick={()=>onRetry(turn)}><RefreshCw size={14}/>Retry message</button></div>:turn.result?<>
          {turn.result.productReports?<ProductComparison reports={turn.result.productReports}/>:turn.result.categoryShortlist?<ProductShortlist report={turn.result} busy={busy} onEstimate={onEstimate && (number=>onEstimate(turn,number))}/>:showProductData?<>
          {focused ? <header className="chat-product-overview"><h2>{overview.name}</h2></header> :
            <ProductIntro overview={overview} direction={turn.result.direction || turn.direction}/>}
          {showComparisonFirst && comparison}
          {!focused && <ImportDecision report={turn.result} onScenario={onScenario && (scenario=>onScenario(turn,scenario))} busy={busy}/>}
          <ProductDataTable report={turn.result}/>
          {!focused && <ProductSourcing report={turn.result}/>}
          {!showComparisonFirst && comparison}
          {!focused && <details className="product-data-details"><summary>Analysis details and source checks</summary>
            <SavedAnswer report={turn.result}/>
            <InvestmentEvidence report={turn.result}/>
          </details>}
        </>:legacyCategory?<Answer value="Recheck sources for product options in this category."/>:turn.result.trendRoundup?<TrendAnswer report={turn.result} busy={busy} onEstimate={number=>onEstimate(turn,number)}/>:turn.result.marketplace?.categoryRanking?<EbayCategoryAnswer report={turn.result} busy={busy} onEstimate={number=>onEstimate(turn,number)} onCategory={name=>onCategory(turn,name)}/>:<SavedAnswer report={turn.result}/>}
          {turn.result.marketplace && <MarketplaceEvidence market={turn.result.marketplace} busy={busy} onEstimate={number=>onEstimate(turn,number)}/>}
          {turn.result.offerComparison && <OfferComparison comparison={turn.result.offerComparison} hideAutomatic={Boolean(turn.result.competitorAnalysis?.currencyGroups?.length)}/>}
          {turn.result.platformCoverage && <PlatformCoverage entries={turn.result.platformCoverage}/>}
          {turn.result.inlineEstimate && !turn.result.categoryShortlist && !legacyCategory && <Answer value={turn.result.inlineEstimate}/>}
          {turn.result.marketplace?.platform==='eBay'&&turn.result.marketplace.status==='pending'&&turn.result.marketplace.marketTimeZone==='Asia/Shanghai'&&<button className="chat-action" disabled={busy} onClick={()=>onChinaProducts(turn)}>See today’s Taobao, Tmall and JD products <ArrowUpRight size={12}/></button>}
          {turn.result.launchResearch && !turn.result.marketplace && <MarketplaceEvidence market={{highlights:turn.result.launchResearch.records,attempts:turn.result.launchResearch.attempts}}/>}
          {turn.result.websiteScan && <WebsiteEvidence report={turn.result} coverageOnly={turn.result.websiteScan.rankOnly} busy={busy} onContinue={()=>onScanMore(turn)}/>}
          {turn.result.chinaTrend?.measurementStatus==='today' && turn.result.sections?.[0]?.items?.[0] && <EvidencePanel item={turn.result.sections[0].items[0]}/>}
          {!showProductData&&<SourceQuality report={turn.result}/>}<ResearchActions turn={turn} onReport={onReport} onEvidence={onEvidence} onRecheck={onRecheck} busy={busy}/></>:<p className="thinking job-status" role="status"><LoaderCircle size={15} className="spin"/>{queue||'Analyzing…'}</p>}
        </MarketplacePriceLookup>
      </div></div>
    </article>})}
  </section>
}
