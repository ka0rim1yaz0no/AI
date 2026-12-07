import assert from 'node:assert/strict'
import {readFile,writeFile} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import {chromium,expect} from '@playwright/test'

const site=(process.env.AISSISTLY_CHECK_SITE||'https://aissistly.srv1624366.hstgr.cloud').replace(/\/$/,'')
const out=fileURLToPath(new URL('.',import.meta.url))
const layoutOnly=process.argv.includes('--layout-only')
const prior=layoutOnly?JSON.parse(await readFile(out+'/followups-and-layout.json','utf8')):null
const inputs=['whats the top 1 seller in china based on ebay','check it','is the Huawei Mate 60 Pro the best seller today?']
const browser=await chromium.launch({headless:true,executablePath:process.env.AISSISTLY_CHROME||undefined})
const ctx=await browser.newContext({viewport:{width:1440,height:960},reducedMotion:'reduce'})
const page=await ctx.newPage()
const own=new Set()
const observations=[]
const screenshots=[]
const failures=[]
let ambiguousLabel=null
async function submit(question){
  const n=await page.locator('.chat-turn').count()
  const job=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/research',{timeout:30000})
  await page.getByLabel('Product or question').fill(question)
  await page.getByRole('button',{name:'Analyze product',exact:true}).click()
  const r=await job
  assert.equal(r.status(),202)
  const ack=await r.json()
  own.add(ack.chatId)
  const turn=page.locator('.chat-turn').nth(n)
  await expect(turn.locator('.chat-answer')).toBeVisible({timeout:260000})
  const jobResponse=await ctx.request.get(site+'/api/jobs/'+encodeURIComponent(ack.id))
  const state=await jobResponse.json()
  assert.equal(state.status,'done')
  return {turn,report:state.result,chatId:ack.chatId,question,text:await turn.locator('.chat-answer').innerText()}
}

async function ebay(){
  let chatId
  for(const question of inputs){
    const ex=await submit(question)
    if(chatId)assert.equal(ex.chatId,chatId)
    chatId=ex.chatId
    const market=ex.report.marketplace||{}
    const all=ex.report.sections.flatMap(s=>s.items||[])
    observations.push({question,checkedAt:ex.report.checkedAt,visible:ex.text.slice(0,1600),platform:market.platform||null,marketScope:market.scope||null,attempts:(market.attempts||[]).length})
    assert.ok(/ebay/i.test(ex.text)||market.platform==='eBay','The question lost its eBay context')
    assert.ok(!ex.report.chinaTrend&&!ex.report.trendRoundup,'An eBay question was silently answered with Chinese platform charts')
    const claim=all.find(r=>r.status==='sourced'&&r.recordUrl&&r.recordLocator&&r.checkedAt&&((r.country||'').match(/China|中国/i)))
    if(!claim)assert.match(ex.text,/unverified|pending|unable|cannot|can.t verify|couldn.t|no (?:verified|public|dated)|未核实|待核实/i)
    if(question===inputs[2])assert.match(ex.text,/Huawei|Mate\s*60|华为/i,'The named model needs an explicit verdict')
  }
}

async function portfolio(){
  await page.getByRole('button',{name:'New chat',exact:true}).click()
  let ex=await submit('List trending physical products across categories in China today, with multiple products in each category where available.')
  let scan=ex.report.trendRoundup
  observations.push({question:ex.question,checkedAt:ex.report.checkedAt,visible:ex.text.slice(0,1050),
    scope:scan?.scope||null,productCount:scan?.records.length||0})
  if(!scan?.records?.length){
    failures.push({name:'multi-product wording',message:'The multi-category request did not return a physical shortlist.'})
    await page.getByRole('button',{name:'New chat',exact:true}).click()
    ex=await submit('What is trending in China?')
    scan=ex.report.trendRoundup
    observations.push({question:ex.question,checkedAt:ex.report.checkedAt,productCount:scan?.records.length||0})
  }
  assert.ok(scan?.records?.length,'Missing physical product list')
  const distinct=new Set(scan.records.map(r=>r.marketplace+' '+r.product))
  assert.ok(distinct.size>=3,'The positive answer must show multiple distinct products')
  const answer=ex.turn.locator('.chat-answer')
  for(const [label,width,height] of [['desktop',1440,960],['mobile',390,844]]){
    await page.setViewportSize({width,height})
    const categoryPanels=answer.locator('.trend-category')
    const categories=[]
    for(const panel of await categoryPanels.all()){
      const name=await panel.locator('h4').innerText()
      const more=panel.locator('.trend-more')
      if(await more.count()&&!await more.evaluate(el=>el.open))await more.locator(':scope > summary').click()
      const cards=panel.locator('.trend-list > .trend-item')
      const names=[]
      for(const card of await cards.all()){
        await expect(card).toBeVisible()
        await expect(card.locator('.trend-date')).toContainText(scan.date)
        assert.ok(await card.locator('.ec-evidence-panel').count(),'Product lacks a source evidence panel')
        names.push((await card.locator('strong').first().innerText()).trim())
        if(names.at(-1).includes('凡士林积雪草')){
          const text=await card.locator('.trend-product').innerText()
          assert.doesNotMatch(text,/Petroleum Jelly/i,'The publisher did not establish this ingredient')
          ambiguousLabel={product:names.at(-1),status:'verified on live card',publishedDate:scan.date,
            checkedAt:ex.report.checkedAt,unsupportedLabelVisible:false}
        }
      }
      if(names.length)categories.push({name,products:[...new Set(names)]})
    }
    assert.ok(categories.length>=2,'Expected expandable product categories')
    assert.ok(categories.some(c=>c.products.length>=2),'No expanded category contained two distinct product titles')
    const first=categoryPanels.nth(categories.findIndex(c=>c.products.length>=2))
    await first.locator('h4').evaluate(el=>el.scrollIntoView({block:'start'}))
    const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1)
    assert.equal(overflow,false,'Product list overflows the viewport')
    const path='AISSISTLY-products-'+label+'.png'
    await page.screenshot({path:out+'/'+path})
    screenshots.push({layout:label,width,height,file:path,categories})
  }
}

try{
  await page.goto(site,{timeout:45000})
  const checks=layoutOnly?[['product layouts',portfolio]]:[['eBay conversation',ebay],['product layouts',portfolio]]
  for(const [name,check] of checks){
    try{await check()}
    catch(err){failures.push({name,message:String(err)});console.error(name,String(err))}
  }
  if(failures.length)process.exitCode=1
}finally{
  const past=prior?.observations?.filter(o=>inputs.includes(o.question))||[]
  await writeFile(out+'/followups-and-layout.json',JSON.stringify({checkedAt:new Date().toISOString(),site,
    ...(prior?{earlierConversationCheck:prior.checkedAt}:{}),observations:[...past,...observations],screenshots,ambiguousLabel,failures},null,2)+'\n')
  for(const chatId of own)await ctx.request.delete(site+'/api/chats/'+encodeURIComponent(chatId))
  await browser.close()
}
