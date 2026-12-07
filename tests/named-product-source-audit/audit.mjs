import assert from 'node:assert/strict'
import {writeFile} from 'node:fs/promises'
import {chromium,expect} from '@playwright/test'

const mode=process.argv[2] || 'candidate'
assert.ok(['baseline','candidate','live'].includes(mode))
const base=process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud'
const live=new URL(base).hostname==='aissistly.srv1624366.hstgr.cloud'
if(mode==='live')assert.ok(live,'The live capture must target the public app.')
const browser=await chromium.launch({headless:true,executablePath:process.env.AISSISTLY_CHROME||undefined,
  args:['--disable-webgl','--disable-background-timer-throttling','--disable-renderer-backgrounding']})
const contexts=[], observations=[], checks=[]
const named='what can be the cost and profit if i invest Huawei Mate 60 Pro  product to US'
const follow='What would it cost to import that product?'
const tested=new Date().toISOString()
function check(name,pass){checks.push({name,pass:Boolean(pass)})}
async function workspace(){
  const context=await browser.newContext({viewport:{width:1280,height:950},reducedMotion:'reduce'})
  const page=await context.newPage()
  const session={context,page,chats:new Set()}
  contexts.push(session)
  await page.goto(base)
  return session
}
async function turn(user,prompt){
  const {page,context}=user
  const index=await page.locator('.chat-turn').count()
  await page.getByLabel('Product or question').fill(prompt)
  const [response]=await Promise.all([
    page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/research',{timeout:90000}),
    page.getByRole('button',{name:'Analyze product',exact:true}).click()
  ])
  assert.equal(response.status(),202)
  const {id,chatId}=await response.json()
  user.chats.add(chatId)
  const view=page.locator('.chat-turn').nth(index)
  await expect(view.locator('.chat-answer')).toBeVisible({timeout:190000})
  const job=await (await context.request.get(base+'/api/jobs/'+id)).json()
  assert.equal(job.status,'done')
  const report=job.result
  const fields=['label','value','status','recordUrl','recordLocator','checkedAt','observationDate','effectiveDate','validUntil','currency','unit','conditions','variant','sku','priceRole','useForCost','actionablePrice']
  const records=(report.sections||[]).flatMap(s=>(s.items||[]).map(r=>Object.fromEntries(fields.filter(k=>r[k]!==undefined).map(k=>[k,r[k]]))))
  const visible=await view.locator('.chat-answer').innerText()
  const summary={prompt,title:report.title,answer:report.answer||visible,visible,direction:report.direction,
    product:report.investmentContext?.selected,channel:report.investmentContext?.channel,
    records,attempts:report.productEvidence?.attempts||[],economicInputs:report.economicInputs,sourceCount:report.sources?.length||0}
  observations.push(summary)
  return {id,chatId,summary,report,request:response.request().postDataJSON()}
}
function judgeRow(label,obj){
  const {summary:s,report}=obj
  const text=s.title+' '+s.visible
  check(label+' recalls exact phone in visible answer',/Huawei Mate 60 Pro/i.test(text)&&!/Mate 60 Pro\+/.test(s.title))
  check(label+' has transaction context',!!report.investmentContext && /freight|landed|supplier|duties|quote|quotation/i.test(s.visible))
  check(label+' states material inputs are unknown',/supplier|wholesale|trade quote|procurement/i.test(s.visible)&&/freight|international shipping|shipping terms/i.test(s.visible))
  check(label+' avoids generic margin lesson',!/^gross profit per unit is the selling price|^gross margin.{0,90}(?:selling price|revenue)/i.test(s.visible))
  check(label+' does not calculate unsupported profit',!(report.sections||[]).some(s=>s.items?.some(r=>r.status==='calculated'&&/projected order contribution|break-even selling price/i.test(r.label))))
}
async function exercise(){
  const a=await workspace(),b=await workspace()
  const status=await (await a.context.request.get(base+'/api/status')).json()
  check('local-only cost policy',status.costPolicy==='local-only'&&!status.externalAIAvailable&&!status.externalImagesAvailable)
  const orderWith=()=>turn(a,named+' on ebay'),orderWithout=()=>turn(b,named)
  // Only two isolated sessions participate. Public requests are always sequential.
  const [initial,other]=live?[await orderWith(),await orderWithout()]:await Promise.all([orderWith(),orderWithout()])
  const second=await turn(a,follow)
  let withheld
  if(!live&&mode==='candidate'){
    await b.page.route('**/api/research',async route=>{
      withheld=route.request().postDataJSON()
      await route.fulfill({status:429,contentType:'application/json',body:JSON.stringify({error:'Research temporarily unavailable. Please retry.'})})
    },{times:1})
    await b.page.getByLabel('Product or question').fill(follow)
    await b.page.getByRole('button',{name:'Analyze product',exact:true}).click()
    await expect(b.page.getByRole('button',{name:'Retry message'})).toBeVisible()
  }
  const third=await turn(a,follow)
  for(const [label,obj] of [['eBay',initial],['standalone',other],['first follow-up',second],['second follow-up',third]])judgeRow(label,obj)
  check('eBay scope survives consecutive follow-ups',[initial,second,third].every(x=>/ebay/i.test(x.summary.channel||x.summary.visible)))
  check('different user can ask without eBay',!other.summary.channel||!/^ebay$/i.test(other.summary.channel))
  const records=initial.summary.records
  check('verified original Huawei record',records.some(r=>r.status==='sourced'&&/consumer\.huawei\.com/i.test(r.recordUrl)&&r.recordLocator&&r.checkedAt))
  check('retailer comparisons have identity and date, or exact opening failure recorded',records.some(r=>r.status==='sourced'&&r.recordUrl&&r.recordLocator&&r.checkedAt&&/retail|asking|offer|listing/i.test(r.label+' '+r.conditions))||initial.summary.attempts.some(r=>r.url&&/block|stock|unavailable|access|timeout|fail/i.test(JSON.stringify(r))))
  check('recipient sees specific evidence or an exact access outcome',initial.summary.sourceCount>1||initial.summary.attempts.some(r=>r.url&&/block|unavailable|timeout|fail/i.test(JSON.stringify(r))))
  const launch=records.filter(r=>/consumer\.huawei\.com/i.test(r.recordUrl)&&r.currency==='CNY'&&/launch|histor/i.test(r.conditions+' '+r.label))
  check('unnamed storage remains open across published launch variants',[
    ['256GB','6499','2023-09-08'],['512GB','6999','2023-08-29'],['1TB','7999','2023-09-08']
  ].every(([size,amount,date])=>launch.some(r=>r.variant?.includes(size)&&String(r.value).replaceAll(',','').includes(amount)&&[r.observationDate,r.effectiveDate].includes(date))))
  const singapore=records.filter(r=>/xtechzplus\.com/i.test(r.recordUrl))
  check('Singapore prices preserve SGD and exact variant, or publisher outcome is explicit',singapore.length
    ?singapore.every(r=>r.currency==='SGD'&&/12GB.{0,9}512GB/i.test(r.variant)&&r.recordLocator&&r.checkedAt)
    :initial.summary.attempts.some(r=>/xtechzplus\.com/i.test(r.url)&&r.reason&&['unavailable','opened-no-match'].includes(r.status)))
  check('no historical retail or shop asking price becomes supplier cost',records.filter(r=>r.priceRole&&!/completed-marketplace-sale/.test(r.priceRole)).every(r=>r.useForCost!==true)&&!Number(initial.report.economicInputs?.unitPrice))
  check('eBay sold lookup yields dated paid transaction or specific disclosed source outcome',
    records.some(r=>r.priceRole==='completed-marketplace-sale'&&r.observationDate&&r.recordLocator&&r.recordUrl)||
    initial.summary.attempts.some(r=>/ebay\.com/i.test(r.url)&&r.reason&&r.checkedAt&&['unavailable','opened-no-match'].includes(r.status)))
  check('different workspace cannot read first job',(await b.context.request.get(base+'/api/jobs/'+initial.id)).status()===404)
  check('different workspace cannot read first conversation',(await b.context.request.get(base+'/api/chats/'+initial.chatId)).status()===404)
  if(!live&&mode==='candidate'){
    const retried=b.page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/research')
    await b.page.getByRole('button',{name:'Retry message'}).click()
    const response=await retried
    check('retry preserves private chat and turn identifiers',response.status()===202&&['turnId','chatId'].every(key=>response.request().postDataJSON()[key]===withheld[key]))
    const recovered=b.page.locator('.chat-turn').nth(1).locator('.chat-answer')
    await expect(recovered).toBeVisible({timeout:190000})
    check('retry recovers phone in second workspace after temporary 429',/Huawei Mate 60 Pro/i.test(await recovered.innerText()))
    check('other user completed while first workspace had an error',third.summary.visible.includes('Mate 60 Pro'))
    const secondHistory=await (await b.context.request.get(base+'/api/chats/'+other.chatId)).json()
    check('second workspace has exactly two private turns after retry',(secondHistory.turns||secondHistory.chat?.turns||[]).length===2)
    // Replay an already accepted request exactly, as when a connection carrying the 202 was lost.
    const replay=await a.context.request.post(base+'/api/research',{data:initial.request})
    check('replay of accepted request returns original job',replay.status()===202&&(await replay.json()).id===initial.id)
    const history=await (await a.context.request.get(base+'/api/chats/'+initial.chatId)).json()
    check('idempotent replay retains three distinct turns',(history.turns||history.chat?.turns||[]).length===3)
  }
}
try{
  await exercise()
}finally{
  for(const user of contexts)for(const chat of user.chats){
    const removed=await user.context.request.delete(base+'/api/chats/'+chat)
    if(mode==='live')check('own disposable chat removed',removed.ok()&&(await user.context.request.get(base+'/api/chats/'+chat)).status()===404)
  }
  await browser.close()
  const result={tested,base,mode,checks,observations}
  await writeFile(new URL(mode+'-results.json',import.meta.url),JSON.stringify(result,null,2)+'\n')
  console.log(JSON.stringify({mode,passed:checks.filter(x=>x.pass).length,total:checks.length,failed:checks.filter(x=>!x.pass).map(x=>x.name),answers:observations.map(x=>x.visible.slice(0,180))}))
}
if(mode!=='baseline')assert.ok(checks.length>0&&checks.every(c=>c.pass),'See the captured results for failed black-box criteria.')
