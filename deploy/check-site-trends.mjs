import assert from 'node:assert/strict'
import {mkdir} from 'node:fs/promises'
import {chromium,expect} from '@playwright/test'

const site=(process.env.AISSISTLY_CHECK_SITE||'https://aissistly.srv1624366.hstgr.cloud').replace(/\/$/,'')
const productUrl=process.env.AISSISTLY_PRODUCT_URL||'https://www.adafruit.com/product/4884'
const recordUrl=process.env.AISSISTLY_EXPECTED_RECORD_URL||productUrl
const prompt='give me the number 1 trending product in china'
const oldPhone='邦华N91（移动/联通版）'
const oldPhoneQuestion=oldPhone+' is the top 1 trending product in china today?'
const browser=await chromium.launch({headless:true,executablePath:process.env.AISSISTLY_CHROME||process.env.CHROME_PATH||undefined})
const context=await browser.newContext({viewport:{width:1365,height:920},reducedMotion:'reduce'})
const page=await context.newPage()
const created=new Set()
const timeout=300000
async function submit(query,existingChat=null) {
  const index=await page.locator('.chat-turn').count()
  const ack=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/research' && r.request().postDataJSON()?.displayQuery===query,{timeout:25000})
  await page.getByLabel('Product or question').fill(query)
  const started=performance.now()
  await page.getByRole('button',{name:'Analyze product',exact:true}).click()
  const response=await ack
  assert.equal(response.status(),202)
  const {id,chatId,turnId}=await response.json()
  assert.ok(chatId && id)
  if(existingChat)assert.equal(chatId,existingChat,'The follow-up must remain in the same conversation')
  else assert.ok(!created.has(chatId),'Expected an independent new test chat')
  created.add(chatId)
  const turn=page.locator('.chat-turn').nth(index)
  await expect(turn.locator('.chat-answer')).toBeVisible({timeout})
  const durationMs=Math.round(performance.now()-started)
  const job=await page.request.get(site+'/api/jobs/'+encodeURIComponent(id))
  assert.equal(job.status(),200)
  const state=await job.json()
  assert.equal(state.status,'done')
  return {turn,report:state.result,chatId,turnId,durationMs}
}
async function open(details) {
  if(!await details.evaluate(el=>el.open))await details.locator(':scope > summary').click()
}
async function recheck(previous){
  const turns=page.locator('.chat-turn')
  const index=await turns.count()
  const ack=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/research'&&r.request().postDataJSON()?.displayQuery==='Recheck sources',{timeout:25000})
  const started=performance.now()
  await previous.turn.getByRole('button',{name:'Recheck sources'}).click()
  const response=await ack
  assert.equal(response.status(),202)
  const {id,chatId,turnId}=await response.json()
  assert.equal(chatId,previous.chatId)
  assert.notEqual(turnId,previous.turnId)
  await expect(turns).toHaveCount(index+1)
  const turn=turns.nth(index)
  await expect(turn.locator('.chat-answer')).toBeVisible({timeout})
  const durationMs=Math.round(performance.now()-started)
  const job=await page.request.get(site+'/api/jobs/'+encodeURIComponent(id))
  assert.equal(job.status(),200)
  const state=await job.json()
  assert.equal(state.status,'done')
  return {turn,report:state.result,chatId,turnId,durationMs}
}
async function checkEvidence(panel,row) {
  await expect(panel.locator(':scope > summary')).toHaveText(/View evidence/i)
  await open(panel)
  assert.ok(row.quality?.status && row.quality?.checkedAt,'No dated source assessment saved with the figure')
  await expect(panel.locator('.source-check')).toContainText(row.quality.label)
  const exact=panel.locator('dt').filter({hasText:/^Exact record$/}).locator('+ dd a')
  await expect(exact).toHaveAttribute('href',new URL(row.recordUrl).href)
  await expect(panel.locator('dt').filter({hasText:/^Record locator$/}).locator('+ dd')).toHaveText(row.recordLocator)
  const checked=panel.locator('dt').filter({hasText:/^Date checked$/}).locator('+ dd')
  if(row.chartTiming)await expect(checked).toContainText(localDay(new Date(row.checkedAt)))
  else await expect(checked).toHaveText(row.checkedAt.slice(0,10))
  await expect(panel).toContainText(String(row.value))
}
const chartId=r=>r.id||r.chartId
const localDay=date=>new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(date)
const chartItem=(turn,record)=>turn.locator('.trend-roundup .trend-item[data-chart-id='+JSON.stringify(chartId(record))+']')
function evidenceRow(report,record){
  const found=report.sections.flatMap(s=>s.items).filter(r=>r.value===record.product && r.recordUrl===record.chartUrl && r.recordLocator===record.recordLocator && r.checkedAt===record.checkedAt)
  assert.equal(found.length,1,'Expected one exact stored evidence row for '+chartId(record))
  return found[0]
}
function sameDayRecord(record,today,report){
  const end=record.periodEnd||record.observationDate
  assert.equal(record.timing,'today','A current trend response included stale or undated evidence')
  assert.ok(end,'Missing publisher measurement or observation date')
  const date=/^\d{4}-\d\d-\d\d$/.test(end)?end:localDay(new Date(end))
  assert.equal(date,today,'Publisher observation predates China’s current calendar day')
  assert.equal(localDay(new Date(record.checkedAt)),today,'The reported chart was not checked on this China day')
  assert.ok(!record.liveUnavailable,'Older fallbacks cannot support a current trend')
  assert.equal(record.dateProof?.day,today)
  assert.ok(record.dateProof.basis && record.dateProof.locator,'Missing publisher date proof for '+chartId(record))
  assert.ok(report.sections.flatMap(section=>section.items).some(row=>row.recordUrl===record.chartUrl && row.recordLocator===record.dateProof.locator),
    'The date proof must be saved with its exact source record')
}
function stats(result){
  const rs=result.report.trendRoundup.records
  return {durationMs:result.durationMs,opened:rs.filter(r=>!r.cached).length,cached:rs.filter(r=>r.cached&&!r.liveUnavailable).length,previous:rs.filter(r=>r.liveUnavailable).length}
}
const retailMarkets=['Taobao','Tmall','JD']
const retailPublishers={'rrquan.com':'RenRenQuan','fgeyun.com':'YunFangGe','tky.com':'TaoKeYi','jd.com':'JD','diuji.com':'DiuJi','solotoken.cn':'SoloToken'}
const publisherHost=url=>Object.keys(retailPublishers).find(h=>new URL(url).protocol==='https:' && (new URL(url).hostname===h||new URL(url).hostname.endsWith('.'+h)))
async function checkRoundup({turn,report},checkPanels=true,rankOne=false){
  const roundup=report.trendRoundup
  assert.ok(Array.isArray(roundup?.records),'Missing marketplace report')
  assert.equal(roundup.policyVersion,'publisher-today-v1')
  assert.equal(roundup.date,localDay(new Date(report.checkedAt)))
  assert.ok(roundup.summary && /China|中国/i.test(roundup.summary))
  if(rankOne)assert.match(roundup.summary,/nationwide|across China|national|全国/i)
  assert.equal(roundup.scope.retailScope,true)
  if(rankOne)assert.equal(roundup.scope.firstOnly,true)
  assert.deepEqual([...roundup.scope.platforms].sort(),retailMarkets.map(x=>x.toLowerCase()).sort())
  const root=turn.locator('.trend-roundup')
  await expect(root).toBeVisible({timeout})
  const records=roundup.records
  const main=records
  if(!rankOne){
    assert.ok(new Set(main.map(r=>r.product)).size>=2,'Need actual same-day physical products')
    assert.ok(new Set(main.map(r=>r.category)).size>=2,'Need distinct consumer product categories')
  }
  const categories=root.locator('.trend-category')
  if(main.length)assert.ok(await categories.count(),'Expected product cards grouped by category')
  for(const section of await categories.all()){
    await expect(section.locator('h4')).toBeVisible()
    assert.ok(await section.locator(':scope > .trend-list > .trend-item').count(),'Category opened without product cards')
    const more=section.locator('.trend-more')
    if(await more.count())await open(more)
  }
  for(const market of retailMarkets){
    if(!main.some(r=>r.marketplace===market)){
      assert.match(roundup.coverageNote||'',new RegExp(market,'i'),'Missing coverage must be disclosed for '+market)
      await expect(root).toContainText(roundup.coverageNote)
    }
  }
  for(const record of records){
    assert.ok(record.platform&&record.category&&record.product&&record.chartTitle&&record.metric&&record.recordLocator&&record.checkedAt)
    assert.ok(retailMarkets.includes(record.marketplace))
    assert.doesNotMatch(record.category,/PC games|paid apps|streaming|digital downloads/i)
    assert.ok(Number.isInteger(record.rank)&&record.rank>=1)
    if(record.rank>1)assert.equal(record.rank,record.sourcePosition,'Filtered rows must retain the publisher’s actual position')
    if(rankOne){
      assert.equal(record.rank,1,'A literal #1 question must never substitute a lower-ranked listing')
      assert.equal(record.sourcePosition||record.sourceRank,1,'Missing proof of the original #1 position')
    }
    assert.ok(Number.isFinite(Date.parse(record.checkedAt)))
    const host=publisherHost(record.chartUrl)
    assert.ok(host,'Unexpected retail chart publisher '+record.chartUrl)
    assert.ok(report.sources.some(s=>s.url===record.chartUrl&&s.evidenceRole==='record'),'Source is missing from report evidence')
    const e=evidenceRow(report,record)
    assert.equal(e.quality?.checkedAt,record.checkedAt)
    assert.equal(e.chartTiming,record.timing)
    sameDayRecord(record,roundup.date,report)
    assert.deepEqual(e.period??null,record.period??null)
    if(record.publicationDate&&!record.periodEnd&&!record.observationDate&&!record.rollingHours)
      assert.ok(!['today','recent'].includes(record.timing),'Page publication alone cannot establish a measured current rank')
    const item=chartItem(turn,record)
    await expect(item).toHaveCount(1)
    await expect(item).toBeVisible()
    await expect(item).toContainText(record.product)
    await expect(item).toContainText(record.platform)
    await expect(item).toContainText(record.marketplace)
    await expect(item).toContainText(record.category)
    await expect(item.locator('.trend-date')).toContainText(localDay(new Date(record.checkedAt)))
    await expect(item.locator('.trend-placement')).toHaveAttribute('aria-label','Chart rank '+record.rank)
    if(record.productUrl&&record.productUrl!==record.chartUrl)
      await expect(item.getByRole('link',{name:'Open product listing'})).toHaveAttribute('href',new URL(record.productUrl).href)
  }
  if(checkPanels&&main.length){
    const first=main[0]
    const second=main.find(r=>r.marketplace!==first.marketplace)
    for(const record of [first,second].filter(Boolean)){
      const panel=chartItem(turn,record).locator('.ec-evidence-panel').first()
      await checkEvidence(panel,evidenceRow(report,record))
      await expect(panel).toContainText(record.metric)
    }
  }
  return main
}
async function checkScoped(query,chatId,market,category,required=false){
  const result=await submit(query,chatId)
  const scan=result.report.trendRoundup
  assert.ok(scan?.scope?.retailScope,'The follow-up lost its marketplace context')
  assert.equal(scan.policyVersion,'publisher-today-v1')
  assert.deepEqual(scan.scope.platforms,[market.toLowerCase()])
  await expect(result.turn.locator('.trend-roundup')).toBeVisible()
  const observed=scan.records||[]
  if(required)assert.ok(observed.length,'Expected a current source-backed product in the requested scope')
  if(!observed.length)await expect(result.turn.locator('.chat-answer')).toContainText(/pending|unverified|couldn.t|could not|no .*verified|no .*published|未核实|待核实/i)
  for(const record of observed){
    sameDayRecord(record,scan.date,result.report)
    assert.equal(record.marketplace,market)
    assert.match(record.category+' '+record.product,category,'Product outside requested scope')
    const evidence=evidenceRow(result.report,record)
    assert.ok(publisherHost(record.chartUrl)&&evidence.quality?.checkedAt)
  }
  console.log(JSON.stringify({check:'Scoped physical product question',query,market,scope:scan.scope,matched:observed.length,durationMs:result.durationMs}))
  return result
}
async function checkEbay({turn,report,durationMs}){
  const market=report.marketplace
  assert.equal(market?.platform,'eBay')
  assert.ok(market.modes.includes('newest'))
  assert.equal(market.marketTimeZone,'America/Los_Angeles')
  const day=new Intl.DateTimeFormat('en-CA',{timeZone:market.marketTimeZone,year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(report.checkedAt))
  assert.equal(market.currentDay,day)
  const targets=(market.attempts||[]).filter(s=>{
    if(!s.url)return false
    const url=new URL(s.url)
    return ['www.ebay.com','ebay.com'].includes(url.hostname)&&url.protocol==='https:'&&
      ((url.pathname.startsWith('/sch/')&&url.searchParams.get('_sop')==='10')||/^\/itm\/(?:[^/]+\/)?\d{9,15}\/?$/.test(url.pathname))
  })
  assert.ok(targets.length,'Expected an actual newly-listed search or original eBay item URL')
  const details=turn.locator('details').filter({has:page.locator('summary').filter({hasText:/^Sources checked/i})})
  await expect(details.locator('summary')).toBeVisible()
  await open(details)
  for(const target of targets){
    await expect(details.locator('a[href='+JSON.stringify(target.url)+']').first()).toBeVisible()
    assert.ok(target.reason||target.status)
  }
  await expect(turn.locator('.chat-answer')).not.toContainText(/share a category|provide a category to (?:continue|begin)/i)
  const rows=market.highlights||[]
  if(!rows.length){
    assert.equal(market.status,'pending')
    await expect(turn.locator('.chat-answer')).toContainText(/unverified|pending|couldn.t verify|could not verify/i)
  }
  for(const [index,row] of rows.entries()){
    if(row.unit!=='listing identity')assert.equal(row.effectiveDate||row.observationDate,day,'Claim is outside the eBay US calendar day')
    const dated=report.sections.flatMap(s=>s.items).find(r=>r.recordUrl===row.recordUrl&&r.recordLocator===row.recordLocator)
    assert.ok(dated?.checkedAt&&dated.recordUrl&&dated.recordLocator)
    await checkEvidence(turn.locator('.web-fact').nth(index).locator('.ec-evidence-panel'),dated)
  }
  console.log(JSON.stringify({check:'eBay newest listing and manufacturer launch',day,durationMs,verified:rows.length,scope:market.status,attempts:targets.map(x=>({url:x.url,status:x.status,reason:x.reason}))}))
}
try {
  assert.equal((await page.goto(site,{timeout:45000})).status(),200)
  await page.getByLabel('Product or question').waitFor()
  await page.evaluate(()=>{
    window.marketFocusShown=false
    new MutationObserver(()=>{if(document.querySelector('[aria-label="Clarify market focus"]'))window.marketFocusShown=true}).observe(document.body,{childList:true,subtree:true})
  })
  const top=await submit(prompt)
  assert.equal(await page.evaluate(()=>window.marketFocusShown),false,'Unexpected market-focus clarification')
  const topRows=await checkRoundup(top,true,true)
  await mkdir('test-results',{recursive:true})
  await page.screenshot({path:'test-results/AISSISTLY-trend-result.png',fullPage:true})
  console.log(JSON.stringify({check:'Literal #1 from today',...stats(top),positions:topRows.map(r=>({market:r.marketplace,rank:r.rank,date:r.observationDate||r.periodEnd,url:r.chartUrl}))}))
  await page.getByRole('button',{name:'New chat',exact:true}).click()
  const ranked=await submit('What is trending in China?')
  const firstRecords=await checkRoundup(ranked)
  console.log(JSON.stringify({check:'Physical marketplace trends today',...stats(ranked),platforms:[...new Set(firstRecords.map(r=>r.platform))],
    categories:[...new Set(firstRecords.map(r=>r.category))],observations:firstRecords.slice(0,5).map(r=>({product:r.product,platform:r.platform,retailer:r.retailer,signal:r.signal,period:r.period,url:r.chartUrl,checkedAt:r.checkedAt}))}))

  const fresh=await recheck(ranked)
  const freshRows=await checkRoundup(fresh)
  const same=firstRecords.find(r=>freshRows.some(n=>chartId(n)===chartId(r)&&!n.cached))
  assert.ok(same,'Explicit recheck must open a previously observed chart again')
  const updated=freshRows.find(r=>chartId(r)===chartId(same))
  assert.ok(Date.parse(updated.checkedAt)>=Date.parse(same.checkedAt))
  await checkEvidence(chartItem(ranked.turn,same).locator('.ec-evidence-panel').first(),evidenceRow(ranked.report,same))
  const chatResponse=await page.request.get(site+'/api/chats/'+encodeURIComponent(ranked.chatId))
  assert.equal(chatResponse.status(),200)
  const archived=await chatResponse.json()
  assert.equal(archived.turns.length,2)
  assert.deepEqual(archived.turns[0].result.trendRoundup,ranked.report.trendRoundup,'Recheck changed the original chat evidence')
  assert.deepEqual(archived.turns[1].result.trendRoundup,fresh.report.trendRoundup)
  console.log(JSON.stringify({check:'Forced live-source lookup from click to rendered answer',...stats(fresh),previous:same.checkedAt,rechecked:updated.checkedAt}))

  await page.getByRole('button',{name:'New chat',exact:true}).click()
  const warm=await submit("what's trending?")
  await checkRoundup(warm,false)
  assert.ok(stats(warm).cached>=1,'The independent warm chat did not reuse a chart check')
  assert.equal(await page.evaluate(()=>window.marketFocusShown),false)
  console.log(JSON.stringify({check:'Independent warm chat from click to rendered answer',...stats(warm)}))

  await page.getByRole('button',{name:'New chat',exact:true}).click()
  const beauty=await checkScoped('What beauty products are trending on Tmall in China?',null,'Tmall',/beauty|cosmetic|personal care|美妆|个护|眉笔|面膜/i)
  await checkScoped('What about JD instead?',beauty.chatId,'JD',/beauty|cosmetic|personal care|美妆|个护|面膜/i)
  const unsupported=await checkScoped('What about hydraulic turbine impellers?',beauty.chatId,'JD',/hydraulic turbine impeller|水轮机叶轮/i)
  assert.equal(unsupported.report.trendRoundup.records.length,0,'Unsupported item must not borrow another category’s winner')

  await page.getByRole('button',{name:'New chat',exact:true}).click()
  const challenged=await submit(oldPhoneQuestion)
  const rejected=challenged.report.trendRoundup
  assert.ok(rejected?.scope?.candidate,'The named product must retain its verified-ranking scope')
  assert.ok(!rejected.records.some(r=>['today','recent'].includes(r.timing)),'The claimed current phone winner unexpectedly has qualifying evidence; review the source')
  await expect(challenged.turn.locator('.chat-answer')).toContainText(/unverified|verification|未核实|待核实|无法核实|有待核实|不能核实|无法确认/i)
  assert.equal(await page.evaluate(()=>window.marketFocusShown),false)

  await page.getByRole('button',{name:'New chat',exact:true}).click()
  const ebay=await submit('https://www.ebay.com/\ncheck on ebay on what’s the newest launch product on this website')
  await checkEbay(ebay)
  const checkedEbay=await recheck(ebay)
  await checkEbay(checkedEbay)
  assert.ok(Date.parse(checkedEbay.report.checkedAt)>=Date.parse(ebay.report.checkedAt))

  await page.getByRole('button',{name:'New chat',exact:true}).click()
  const product=await submit(productUrl)
  const scan=product.report.websiteScan
  assert.ok(scan?.pages.some(p=>p.url===recordUrl),'The exact expected product page was not opened')
  const sections=product.report.sections
  const row=sections.flatMap(s=>s.items).find(r=>r.recordUrl===recordUrl && r.field==='price' && r.currency && r.recordLocator && /^\d+(?:\.\d+)?$/.test(String(r.value)))
  assert.ok(row,'The opened product page did not yield a currency-qualified observed price')
  const sectionIndex=sections.findIndex(s=>s.items.includes(row)),rowIndex=sections[sectionIndex].items.indexOf(row)
  const records=product.turn.locator('.website-evidence .web-records').first()
  await open(records)
  const productSection=records.locator('.web-product').nth(sectionIndex)
  await open(productSection)
  const fact=productSection.locator('.web-fact').nth(rowIndex)
  await expect(fact.locator(':scope > strong')).toContainText(row.currency)
  await checkEvidence(fact.locator('.ec-evidence-panel'),row)

  await page.reload()
  const restored=page.locator('.chat-turn').last()
  await expect(restored.locator('.user-message')).toContainText(productUrl)
  await expect(restored.locator('.website-evidence')).toBeVisible()
  await restored.getByRole('button',{name:'Open product report'}).click()
  const group=page.locator('.ec-report-group').nth(sectionIndex)
  await open(group)
  await checkEvidence(group.locator('.ec-report-row').nth(rowIndex).locator('.ec-evidence-panel').first(),row)
  console.log(JSON.stringify({check:'Product record and restored report',recordUrl:row.recordUrl,price:row.value,currency:row.currency,locator:row.recordLocator,checkedAt:row.checkedAt}))
} finally {
  try {
    for(const chatId of created){
      const endpoint=site+'/api/chats/'+encodeURIComponent(chatId)
      // A failed UI assertion can precede worker completion; only remove this run's acknowledged chat IDs.
      await expect.poll(async()=> (await page.request.delete(endpoint)).status(),{timeout,intervals:[1000,3000]}).toBe(200)
    }
  } finally {await browser.close()}
}
