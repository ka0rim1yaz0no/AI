import {createContext, useContext} from 'react'

export const MarketplacePriceContext = createContext({
  result:null, busy:false, error:'',
})

export function useMarketplacePrices() {
  return useContext(MarketplacePriceContext)
}

// Rebuild the lookup from the owner's completed job. Reloading a page must
// never require retaining a prompt or a potentially stale amount locally.
export function restoredPriceSearch(job,savedId){
  if(!savedId||job?.id!==savedId||job.status!=='done'||!job.tradelane)return null
  const {direction,report}=job.result||{}
  if(!['CN_US','US_CN'].includes(direction))return null
  const early=job.priceSearch&&{...job.priceSearch,jobId:savedId}
  return turnPriceSearch(early,report,direction,savedId)
}

// Only the server-issued lookup for this job can survive a missing final
// search. Never infer an external query from the chat, title or prior turn.
export function turnPriceSearch(early,report,direction,jobId){
  if(report?.priceSearch?.query)return report.priceSearch
  if(!jobId||early?.jobId!==jobId||typeof early.query!=='string'||!early.query.trim()||
    !['CN_US','US_CN'].includes(direction)||(early.direction||'CN_US')!==direction||
    report?.direction&&report.direction!==direction)return null
  if(!report)return early
  const focus=report.productQueryScope
  if(report.suppressDiscovery||report.trendRoundup||report.launchResearch||report.categoryShortlist||
    report.productReports||report.marketplace?.categoryRanking||
    focus&&(focus.metric!=='price'||focus.scope!=='seller markets checked')||
    report.sourceScope&&(report.sourceScope!=='aliexpress-only'||!early.supplierOnly)||
    report.productEvidence?.aliexpress?.storefrontOnly&&!early.supplierOnly)return null
  const state=report.investmentContext
  const chosen=state?.candidates?.[state.selected]
  if(state?.candidates?.length&&!chosen)return null
  const identity=s=>s.normalize('NFKC').trim().toLowerCase().replace(/\s+/g,' ')
  for(const name of [chosen?.name,report.productOverview?.name]){
    if(name&&(typeof name!=='string'||identity(name)!==identity(early.query)))return null
  }
  return early
}
