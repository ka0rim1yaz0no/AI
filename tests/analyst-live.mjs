import assert from 'node:assert/strict'
import {existsSync} from 'node:fs'
import {mkdir,writeFile} from 'node:fs/promises'
import {performance} from 'node:perf_hooks'
import {chromium,expect} from '@playwright/test'

const site=(process.env.AISSISTLY_CHECK_SITE||'https://aissistly.srv1624366.hstgr.cloud').replace(/\/$/,'')
const systemChrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({headless:true,executablePath:process.env.AISSISTLY_CHROME||process.env.CHROME_PATH||(existsSync(systemChrome)?systemChrome:undefined)})
const observations=[]
const readiness='are u ready to give me the cost and profit of the product that i will discuss with you?'

async function scenario(label,exercise){
  const context=await browser.newContext({reducedMotion:'reduce'})
  const page=await context.newPage()
  const chats=new Set()
  const summary={label,turns:[]}
  observations.push(summary)
  async function turn(query,{image}={}){
    const index=await page.locator('.chat-turn').count()
    const composer=page.getByLabel('Product or question')
    await composer.fill(query)
    if(image)await page.getByLabel('Product photo',{exact:true}).setInputFiles(image)
    const now=performance.now()
    const accepted=page.waitForResponse(response=>new URL(response.url()).pathname==='/api/research'&&response.request().method()==='POST')
    await page.getByRole('button',{name:'Analyze product',exact:true}).click()
    const reply=await accepted
    assert.equal(reply.status(),202)
    const {id,chatId}=await reply.json()
    chats.add(chatId)
    const view=page.locator('.chat-turn').nth(index)
    await expect(view.locator('.answer-actions')).toBeVisible({timeout:180000})
    const job=await (await context.request.get(site+'/api/jobs/'+id)).json()
    assert.equal(job.status,'done')
    const result=job.result
    const rows=result.trendRoundup?.records||result.marketplace?.categoryRanking?.records||[]
    summary.turns.push({query,seconds:Number(((performance.now()-now)/1000).toFixed(2)),
                        title:result.title,answer:result.answer||result.trendRoundup?.summary,
                        categoryRows:rows.map(r=>({product:r.product,category:r.category,platform:r.marketplace||r.platform||r.market,
                                                  record:r.chartUrl,checked:r.checkedAt,date:r.observationDate||null})),
                        checks:result.productEvidence?.attempts||result.marketplace?.attempts||[],
                        sources:(result.sources||[]).map(row=>({url:row.url,locator:row.recordLocator,role:row.evidenceRole}))})
    return {id,chatId,result,view}
  }
  try {
    await page.goto(site)
    await exercise(turn,page,context)
    summary.passed=true
  } catch(error) {
    summary.passed=false
    summary.error=error.message
  } finally {
    for(const id of chats){
      const deleted=await context.request.delete(site+'/api/chats/'+id)
      const missing=await context.request.get(site+'/api/chats/'+id)
      if(deleted.status()!==200 || missing.status()!==404){
        summary.passed=false
        summary.error='Could not verify cleanup of a test chat.'
      }
    }
    await context.close()
  }
}

const checks=[
  ['Live prices in the default chat and saved turn',async (turn,page)=>{
    const {result,view,chatId}=await turn('Moondrop Chu II')
    assert.equal(result.title,'Moondrop Chu II')
    assert.equal(result.productEvidence?.aliexpress?.marketplace,'AliExpress')
    const prices=view.getByRole('table',{name:'Product data'})
    await expect(prices).toBeVisible()
    for(const seller of ['Linsoul','SHENZHENAUDIO']){
      const offer=result.productEvidence.observations.find(row=>row.seller?.toLowerCase().includes(seller.toLowerCase()))
      assert.ok(offer?.value && offer.merchantLocation?.country==='CN',seller)
      const row=prices.locator('.product-data-figure').filter({hasText:seller})
      await expect(row.getByText(offer.value,{exact:true})).toBeVisible()
      await expect(row.getByRole('link',{name:'Seller based in Shenzhen, China'})).toHaveAttribute('href',offer.merchantLocation.recordUrl)
    }
    await page.reload()
    await expect(page.getByRole('table',{name:'Product data'}).getByText('USD 19.54',{exact:true}).first()).toBeVisible()
    assert.ok(chatId)
  }],
  ['Live landed fallback in the default chat',async turn=>{
    const {result,view}=await turn('FNIRSI HS-02A kit to Portland 97201')
    assert.equal(result.title,'FNIRSI HS-02A kit')
    assert.equal(result.sourcingComparison?.destination,'Portland, OR 97201')
    const offer=result.sourcingComparison.offers.find(row=>row.seller==='OpenELAB')
    assert.ok(offer?.components.length>=4)
    await expect(view.getByRole('table',{name:'Product data'})).toBeVisible()
    await expect(view.getByRole('table',{name:'Product data'}).getByRole('row',{name:/^Landed cost/})).toContainText(offer.value)
  }],
  ['Readiness, history, product name and projected contribution',async (turn,page)=>{
    const initial=await turn(readiness)
    assert.equal(initial.result.kind,'general')
    await expect(initial.view.locator('.chat-answer')).toContainText('Send the product name, a listing link, or a photo')
    await expect(initial.view.getByRole('button',{name:'Open product report'})).toHaveCount(0)
    await page.reload()
    await expect(page.locator('.chat-answer')).toHaveCount(1)
    const named=await turn('Glazed stoneware coasters')
    assert.equal(named.result.productCandidates[0].name,'Glazed stoneware coasters')
    assert.match(named.result.answer,/How many units/)
    const amounts=await turn('Quantity: 60\nSupplier unit price: USD 3.20\nFreight: USD 30\nTotal import charges: USD 18\nSelling price: USD 7.50 per unit\nSelling fee: 8%\nFlat selling fee: USD 0.40 per unit\nAll other costs are zero. All 60 units sell.')
    for(const money of ['240.00','450.00','60.00','150.00','4.78'])assert.ok(amounts.result.answer.includes('USD '+money))
    const short=await turn('So how much would I make?')
    assert.match(short.result.answer,/projected order contribution is USD 150\.00/)
    assert.equal(short.result.economicInputs.quantity,60)
    const separate=await browser.newContext()
    try{assert.equal((await separate.request.get(site+'/api/chats/'+initial.chatId)).status(),404)}
    finally{await separate.close()}
  }],
  ['Expired offers, changed quantities and updated quotes',async turn=>{
    await turn(readiness)
    const expired=await turn('Product: Linen utility pouches\nQuantity: 120\nSupplier unit price: USD 4\nQuote valid until: 2020-05-02\nFreight: USD 34')
    assert.match(expired.result.answer,/expired on 2020-05-02/)
    assert.equal(expired.result.economicInputs.unitPrice,undefined)
    const quote=await turn('Supplier unit price: USD 4\nPrice tier: 100-150 pieces\nFreight: USD 34')
    assert.match(quote.result.answer,/USD 514\.00/)
    const revised=await turn('Quantity: 180')
    assert.match(revised.result.answer,/Requote the shipment for 180 units/)
    assert.equal(revised.result.economicInputs.unitPrice,undefined)
    assert.equal(revised.result.economicInputs.freight,undefined)
  }],
  ['Exact product link and its offer provenance',async turn=>{
    await turn('Could you estimate my import costs?')
    const url='https://www.adafruit.com/product/64'
    const {result}=await turn(url)
    assert.ok(result.investmentContext)
    if(result.investmentContext.selected==null){
      assert.ok(result.websiteScan?.skipped?.length || result.investmentContext.choices?.length)
      assert.doesNotMatch(result.answer,/projected order contribution/)
    }else{
      assert.ok(result.productCandidates.some(r=>r.recordUrl?.includes('/product/64')&&r.recordLocator))
      assert.ok(result.productCandidates[0].name)
      assert.equal(result.economicInputs.unitPrice,undefined)
      assert.equal(result.economicInputs.sellingPrice,undefined)
    }
  }],
  ['Photo first and identity confirmation',async turn=>{
    await turn(readiness)
    const {result}=await turn('',{image:'public/models/AISSISTLY-container.webp'})
    assert.equal(result.investmentContext.awaitingProduct,true)
    assert.match(result.answer,/photo|label|confirm/i)
    assert.equal(result.economicInputs,undefined)
    assert.equal(result.sources.length,0)
  }],
  ['Quote comparison, included delivery and payment fee',async (turn,page)=>{
    const quote=await turn('For 55 wool dryer balls, Cedar quotes USD 2.80 a piece plus USD 18 freight. Birch offers USD 3.20 a piece delivered. Compare both quotes.')
    for(const value of ['USD 172.00','USD 176.00','USD 4.00'])assert.ok(quote.result.answer.includes(value))
    await page.getByRole('button',{name:'New chat',exact:true}).click()
    const fee=await turn('Checkout on a USD 45 basket charges a payment fee of 3.2% of the order plus USD 0.19. How much is the fee and payout?')
    assert.match(fee.result.answer,/USD 1\.63/)
    assert.match(fee.result.answer,/USD 43\.37/)
  }],
  ['US customs duty, freight and supplier identity',async (turn,page)=>{
    const prompts=[
      ['What duty applies to glazed stoneware mugs made in China and shipped to the US?','us-duty'],
      ['Can you verify the supplier of ceramic mugs in China? I only have the storefront name and no legal registration number.','supplier'],
      ['What will freight and selling fees cost for 2 cartons of ceramic mugs from Ningbo to Seattle? I have no carrier quote.','shipping-fees'],
    ]
    for(const [q,topic] of prompts){
      const {result}=await turn(q)
      assert.ok(result.referenceTopics.includes(topic))
      assert.ok(result.referenceChecks.length)
      assert.equal(result.decision.verdict,'Pending verification')
      await page.getByRole('button',{name:'New chat',exact:true}).click()
    }
  }],
  ['China import VAT, compliance and intellectual property',async (turn,page)=>{
    await page.locator('.route-toggle').click()
    await page.locator('.route-menu').getByText('USA → China').click()
    for(const [q,topic] of [
      ['How does China calculate import VAT for ceramic bowls imported from the US?','cn-duty'],
      ['Can I legally import and sell an electric kettle in China? I do not have the model number or certification.','compliance'],
      ['Could using a supplier’s unconfirmed logo on my bag create a trademark issue in China?','ip'],
    ]){
      const {result}=await turn(q)
      assert.equal(result.direction,'US_CN')
      assert.ok(result.referenceTopics.includes(topic))
      assert.equal(result.decision.verdict,'Pending verification')
      if(topic==='compliance')assert.equal(result.title,'electric kettle')
      if(topic==='ip'){
        assert.equal(result.referenceTopics[0],'ip')
        assert.match(result.answer,/CNIPA/)
        assert.doesNotMatch(result.answer,/Thomasnet/)
      }
      await page.getByRole('button',{name:'New chat',exact:true}).click()
    }
  }],
  ['Live eBay machine charts and rank scope',async turn=>{
    const {result}=await turn('check ebay the top 1 best seller when it comes to machine')
    const ranked=result.marketplace.categoryRanking
    assert.ok(ranked.categories.length>=3)
    assert.ok(ranked.records.length || ranked.attempts.length)
    assert.ok(ranked.records.every(r=>r.product&&r.chartUrl&&r.recordLocator&&r.checkedAt&&!r.salesCount))
    const next=await turn('What about espresso machines specifically?')
    assert.match(next.result.marketplace.categoryRanking.scope,/Espresso/i)
    assert.ok(next.result.marketplace.categoryRanking.records.every(r=>/Espresso/i.test(r.category)))
  }],
  ['China physical trends and launch-date evidence',async (turn,page)=>{
    const {result}=await turn('What physical products are trending in China today across different categories?')
    const trends=result.trendRoundup
    assert.ok(trends?.searchedCategories?.length>1)
    assert.ok(trends.records.every(r=>r.product&&r.chartUrl&&r.checkedAt))
    assert.ok(trends.records.length || trends.unavailable.length)
    await page.getByRole('button',{name:'New chat',exact:true}).click()
    const launch=await turn("https://www.ebay.com/\nCheck eBay for the newest product launch today.")
    assert.ok(launch.result.marketplace?.modes.includes('newest') || launch.result.launchResearch)
    assert.match(launch.result.answer,/manufacturer|launch announcement/i)
  }],
]

try{
  const status=await browser.newContext()
  const config=await (await status.request.get(site+'/api/status')).json()
  await status.close()
  assert.equal(config.costPolicy,'local-only')
  assert.ok(!config.externalAIAvailable&&!config.externalImagesAvailable)
  const filter=process.argv.slice(2).join(' ').toLowerCase()
  const selected=checks.filter(([name])=>!filter || name.toLowerCase().includes(filter))
  assert.ok(selected.length,'No matching live scenarios')
  for(let i=0;i<selected.length;i+=2)await Promise.all(selected.slice(i,i+2).map(([name,work])=>scenario(name,work)))
  const failures=observations.filter(item=>!item.passed)
  await mkdir('test-results',{recursive:true})
  await writeFile('test-results/AISSISTLY-analyst-live.json',JSON.stringify({checkedAt:new Date().toISOString(),site,observations},null,2)+'\n')
  for(const item of observations)console.log(item.passed?'PASS':'FAIL',item.label,item.turns.length,'turns',item.error||'')
  assert.equal(failures.length,0)
}finally{
  await browser.close()
}
