import assert from 'node:assert/strict'
import {writeFile} from 'node:fs/promises'
import {chromium,expect} from '@playwright/test'

const site=process.env.AISSISTLY_CHECK_SITE||'https://aissistly.srv1624366.hstgr.cloud'
const browser=await chromium.launch({headless:true,executablePath:process.env.AISSISTLY_CHROME||undefined})
const context=await browser.newContext({viewport:{width:1360,height:920},reducedMotion:'reduce'})
const page=await context.newPage()
const created=new Set()
const observations=[]
async function turn(action){
  const index=await page.locator('.chat-turn').count()
  const ack=page.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/research')
  if(typeof action==='string'){
    await page.getByLabel('Product or question').fill(action)
    await page.getByRole('button',{name:'Analyze product',exact:true}).click()
  }else await action()
  const response=await ack
  assert.equal(response.status(),202)
  const {id,chatId}=await response.json()
  created.add(chatId)
  const view=page.locator('.chat-turn').nth(index)
  await expect(view.locator('.chat-answer')).toBeVisible({timeout:120000})
  const job=await (await context.request.get(site+'/api/jobs/'+id)).json()
  assert.equal(job.status,'done')
  const report=job.result
  observations.push({query:report.query,title:report.title,answer:(report.trendRoundup?.summary||report.answer||'').slice(0,3500)})
  return {view,report}
}
try{
  await page.goto(site)
  const status=await (await context.request.get(site+'/api/status')).json()
  assert.equal(status.costPolicy,'local-only')
  assert.ok(!status.externalAIAvailable&&!status.externalImagesAvailable)
  const list=await turn('What physical products are trending in China today across different categories?')
  const item=list.view.locator('.trend-category .trend-item').first()
  const name=await item.locator('.trend-product strong').innerText()
  const selected=await turn(()=>item.getByRole('button',{name:'Estimate import cost and profit'}).click())
  assert.ok((selected.report.title+' '+selected.report.answer).includes(name),'The clicked product must survive the estimate')
  assert.match(selected.report.answer,/quote|freight|quantity|units|pending/i)
  await page.getByRole('button',{name:'New chat',exact:true}).click()
  await turn('Product: Glass garden markers\nQuantity: 40\nSupplier unit price: USD 2.50\nFreight: USD 20')
  const partial=await turn('what can be the cost and profit if i invest to that product to US')
  assert.match(partial.report.title+' '+partial.report.answer,/glass garden markers/i)
  assert.match(partial.report.answer,/120(?:\.00)?/)
  const full=await turn('For these same glass garden markers, all 40 units sell. Supplier unit price USD 2.50, freight USD 20 total, duty USD 8 total, US selling price USD 6 per unit, selling fees USD 0.50 per unit. All other costs are zero. What is the profit on this order?')
  assert.match(full.report.answer,/(?:USD\s*|\$)92(?:\.00)?\b/,'Expected 240 revenue minus 100 purchase, 20 freight, 8 duty and 20 selling fees')
  const out={checkedAt:new Date().toISOString(),site,costPolicy:status.costPolicy,observations}
  await writeFile(new URL('investment-results.json',import.meta.url),JSON.stringify(out,null,2)+'\n')
  console.log(JSON.stringify({selectedProduct:name,orderProfit:92,turns:observations.length,costPolicy:status.costPolicy}))
}finally{
  for(const id of created)await context.request.delete(site+'/api/chats/'+id)
  await browser.close()
}
