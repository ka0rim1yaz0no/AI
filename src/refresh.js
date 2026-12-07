import { economicsOf } from './economics.js'

// Keep manual edits attached to the same claim even if the new search reorders its results.
export function refreshedReport(previous, next) {
  const sections = (next.sections || []).map(section=>({...section,items:[...section.items]}))
  const details = {}, earlierItems = []
  for (const [position, claim] of Object.entries(previous.details || {})) {
    const [groupIndex, rowIndex] = position.split('.').map(Number)
    const oldGroup = previous.sections?.[groupIndex]
    const oldItem = oldGroup?.items?.[rowIndex] || claim.original || claim
    const newGroup = sections.findIndex(group=>group.title===oldGroup?.title)
    const candidates = (sections[newGroup]?.items || [])
      .map((item,index)=>({item,index}))
      .filter(({item})=>item.label===oldItem.label)
    const match = candidates.length===1 ? candidates[0] : candidates.find(({item})=>item.source===oldItem.source && item.value===oldItem.value)
    if(match) details[newGroup+'.'+match.index] = claim
    else earlierItems.push(claim)
  }
  if(earlierItems.length) sections.push({title:'Earlier edited evidence',items:earlierItems})
  const seen = new Set((next.sources || []).map(s=>s.url))
  const older = (previous.sources || []).filter(s=>!seen.has(s.url)).map(s=>({
    ...s,title:s.title.startsWith('Earlier evidence · ')?s.title:'Earlier evidence · '+s.title,
  }))
  const result = {...next,sections,details,freightQuotes:previous.freightQuotes,referenceEvidence:previous.referenceEvidence,referenceFiles:previous.referenceFiles,evidenceResolutions:previous.evidenceResolutions,sources:[...(next.sources || []),...older]}
  if(previous.opportunity && previous.direction===next.direction && previous.title===next.title) {
    result.opportunity=Object.fromEntries(Object.entries(previous.opportunity).map(([scenario,settings])=>[
      scenario,Object.fromEntries(Object.entries(settings||{}).map(([key,record])=>[
        key,record?.reference ? {...record,reviewRequired:true} : {...record},
      ])),
    ]))
  }
  if(!previous.economics)return result
  const state = structuredClone(previous.economics)
  if(!state.testData) {
    const before=economicsOf(previous,previous.direction), defaults=economicsOf(next,next.direction)
    const importedFields=new Set([...Object.keys(previous.economicInputs || {}),...Object.keys(next.economicInputs || {})])
    for(const [scenario,inputs] of Object.entries(state.scenarios)) {
      for(const field of importedFields) {
        if(before.history?.[scenario]?.[field] || before.evidence?.[scenario]?.[field]?.source==='Calculator entry')continue
        inputs[field]=defaults.scenarios.Base[field]
        state.evidence ||= {}
        state.evidence[scenario] ||= {}
        if(defaults.evidence.Base?.[field])state.evidence[scenario][field]=defaults.evidence.Base[field]
        else delete state.evidence[scenario][field]
      }
    }
  }
  result.economics=state
  return result
}
