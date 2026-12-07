import { FileSearch, Globe2 } from 'lucide-react'
import { DocumentLink, EvidencePanel } from './EvidencePanel'
import './websiteEvidence.css'

export default function WebsiteEvidence({report, onContinue, busy=false, coverageOnly=false}) {
  const scan=report.websiteScan
  if (!scan) return null
  const zh=scan.language==='zh'
  const text=(en,cn)=>zh?cn:en
  const sections=report.sections || []
  return <section className="website-evidence" aria-label={text('Website evidence','网站证据')}>
    {!coverageOnly && scan.highlights?.map((row,i)=><div className="web-fact" key={i}><small>{row.variant || row.label}</small>
      <strong>{row.currency && !String(row.value).includes(row.currency)?row.currency+' ':''}{String(row.value)}</strong>
      <EvidencePanel item={row} label={text('View evidence','查看证据')}/></div>)}
    {!coverageOnly && sections.length>0 && <details className="web-records">
      <summary><FileSearch size={15}/>{text('Product details and evidence','商品详情与证据')}</summary>
      {sections.map((section,index)=><details className="web-product" key={section.productId || section.pageUrl || index} open={sections.length===1 || undefined}>
        <summary>{section.title}<small>{section.items.length} {text('fields','项')}</small></summary>
        {section.items.map((row,i)=><div className="web-fact" key={i}>
          <small>{row.label}</small><strong>{row.currency && !String(row.value).includes(row.currency) ? row.currency+' ' : ''}{String(row.value)}</strong>
          <EvidencePanel item={row} label={text('View evidence','查看证据')}/>
        </div>)}
      </details>)}
    </details>}
    {!coverageOnly && scan.conflicts?.length>0 && <details className="web-records"><summary>{text('Compare differing offers','核对有分歧的报价')} ({scan.conflicts.length})</summary>
      {scan.conflicts.map((conflict,i)=><div className="web-fact" key={i}><strong>{conflict.product}</strong><p>{conflict.finding}</p>
        {conflict.offers.map((offer,j)=><div key={j}>{offer.currency} {offer.price} · <DocumentLink value={offer.recordUrl} label={offer.recordLocator}/></div>)}</div>)}
    </details>}
    <details className="web-records"><summary><Globe2 size={15}/>{text('Scan coverage','扫描范围')}<small>{scan.pages.length} {text('pages read','页已读')}</small></summary>
      <ul>{scan.pages.map(p=><li key={p.url}><DocumentLink value={p.url} label={p.title}/><small>{p.checkedAt?.slice(0,10)}</small></li>)}</ul>
      {scan.skipped?.length>0 && <><h4>{text('Pages skipped or unavailable','跳过或无法读取的页面')}</h4><ul>{scan.skipped.map((p,i)=><li key={i}><DocumentLink value={p.url}/><small>{p.reason}</small></li>)}</ul></>}
      {scan.coverage.stopReason && <p>{scan.coverage.stopReason}</p>}
      {scan.limitsReached?.map(note=><p key={note}>{note}</p>)}
      {scan.nextUrls?.length>0 && <p>{scan.nextUrls.length} {text('discovered links remain in this scan.','个已发现链接待查。')}</p>}
    </details>
    {onContinue && scan.nextUrls?.length>0 && <button type="button" className="chat-action" disabled={busy} onClick={onContinue}>{text('Scan more pages','扫描更多页面')}</button>}
  </section>
}
