import assert from 'node:assert/strict'
import {existsSync} from 'node:fs'
import {mkdir, writeFile} from 'node:fs/promises'
import {chromium, expect} from '@playwright/test'

// Public, read-only research in independent temporary browser workspaces.
const origin = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud'
const chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser = await chromium.launch({headless:true, executablePath:process.env.CHROME_PATH || (existsSync(chrome) ? chrome : undefined)})
const cases = [
  {id:'tool', query:'FNIRSI HS-02A kit'},
  {id:'kitchen', query:'AeroPress Original 85A01'},
  {id:'card', query:'Nykthos, Shrine to Nyx THS #223 Simplified Chinese Near Mint'},
  {id:'book', query:'Fourth Wing'},
  {id:'paste', pageText:'Product: Blue ceramic mug\nQuantity: 2\nUnit price: USD 5\nFreight: USD 7\nInsurance: USD 1\nDuty: USD 2\nOther import fees: USD 1\nSelling price: USD 25'},
  {id:'repair', query:'eMoMo RemoP40LA'},
  {id:'link', query:'https://www.adafruit.com/product/4313', direction:'USA → China'},
  {id:'trend', query:'Which physical products are trending across different categories in China?'},
  {id:'photo', photo:'https://cdn-shop.adafruit.com/970x728/4313-07.jpg'},
]
const headings = ['Recommendation','Product and demand','Prices','Landed cost and profit','Competition and risks','Next steps']
const money = n=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(n)
function recentRecord(record, checkedAt) {
  const when=Date.parse(record.observationDate), checked=Date.parse(checkedAt)
  return Number.isFinite(when) && when<=checked && checked-when<=90*86400000
}
async function publicJSON(context,url,originName) {
  assert.equal(new URL(url).origin,originName)
  const response=await context.request.get(url,{timeout:20000,maxRedirects:0})
  assert.equal(response.status(),200,'Reopen publisher record '+url)
  return response.json()
}
async function checkBook(result,figures,view,context) {
  assert.match(result.title,/Fourth Wing/i)
  const commercial=figures.filter(r=>r.priceRole)
  for(const row of commercial) {
    assert.doesNotMatch([row.variant,row.recordLocator,row.recordUrl,row.productName].join(' '),/\benamel[- ]pin\b|\bwingleader[- ]pin\b|fourth-wing[^\s/]*[-_]pin\b/i,'A merchandise accessory entered the novel report')
  }
  const sales=commercial.filter(r=>r.priceRole==='marketplace-completed-sale' && /Fourth Wing/i.test(r.variant)
    && /ISBN 97[89]\d{10}/.test(r.variant) && /hardcover|paperback/i.test(r.variant)
    && r.saleState==='completed' && Number(r.amount)>0 && recentRecord(r,result.checkedAt))
  assert.ok(sales.length,'The novel requires at least one recent completed sale for a named edition')
  const seed=result.calculatorInputs
  const selected=sales.find(s=>seed.name.includes(s.variant) && Number(seed.sellingPrice)===Number(s.amount))
  assert.ok(selected,'The calculator must choose a disclosed edition and preserve its actual sale price')
  assert.ok(seed.name.toLowerCase().includes(selected.condition.toLowerCase()))
  const listing=selected.calculationInputs?.find(x=>x.recordUrl?.startsWith('https://pangobooks.com/api/public/v1/books/'))
  assert.ok(listing,'Pango title summary needs the individual sold listing')
  const {data:original}=await publicJSON(context,listing.recordUrl,'https://pangobooks.com')
  assert.match(original.title,/^Fourth Wing$/i)
  assert.equal(original.availability,'sold')
  assert.ok(selected.variant.includes(original.isbn))
  assert.equal(Number(original.price_usd),Number(selected.amount))
  await expect(view.getByRole('table',{name:'Product data'})).toContainText(selected.value)
}
async function checkCard(result,figures,view,lane,context) {
  const seed=result.calculatorInputs
  const sale=figures.find(r=>r.priceRole==='marketplace-completed-sale' && r.saleState==='completed'
    && r.marketplace==='mana-pool-us' && /THS #223/i.test(r.variant) && /Simplified Chinese/i.test(r.variant)
    && /Non-foil/i.test(r.variant) && /Near Mint/i.test(r.condition) && recentRecord(r,result.checkedAt)
    && Number(r.amount)===seed.sellingPrice && seed.sources.some(s=>s.field==='sellingPrice' && s.date===r.observationDate))
  assert.ok(sale,'The handoff must be anchored to a recent publisher sale of the exact printing')
  for(const field of ['sellingPrice','buyerShipping','totalSellingFee','sellerShipping']) {
    assert.ok(Number.isFinite(seed[field]),'Missing sourced '+field)
    assert.ok(seed.sources.some(s=>s.field===field && s.date && s.checked && /^https:\/\//.test(s.url)),'Missing evidence for '+field)
  }
  const {data}=await publicJSON(context,sale.recordUrl,'https://manapool.com')
  const printing=data.find(card=>card.name==='Nykthos, Shrine to Nyx' && card.set_code.toUpperCase()==='THS' && String(card.number)==='223')
  const original=printing?.variants.find(v=>v.product_id===sale.marketplaceVariantId && v.condition_id==='NM' && v.language_id==='CS' && v.finish_id==='NF')
  assert.ok(original?.recent_sales.some(s=>s.quantity===1 && Date.parse(s.created_at)===Date.parse(sale.soldAt) && s.price===Math.round(seed.sellingPrice*100)),
    'The original printing, condition, sale date and item price must agree')
  const balance=Math.round(100*(seed.sellingPrice+seed.buyerShipping-seed.totalSellingFee-seed.sellerShipping))/100
  assert.ok(figures.some(r=>r.priceRole==='alternate-marketplace-net-proceeds' && Number(r.amount)===balance))
  await view.getByRole('button',{name:'Send figures to calculator'}).click()
  for(const [name,field] of [['Resale price per unit ($)','sellingPrice'],['Shipping collected from buyer per sale ($)','buyerShipping'],
    ['Total marketplace fee per sale ($)','totalSellingFee'],['Seller-paid shipping per sale ($)','sellerShipping']]) {
    await expect(lane.getByLabel(name,{exact:true})).toHaveValue(String(seed[field]))
  }
  const results=lane.getByRole('region',{name:'Calculation results'})
  await expect(results).toContainText(money(balance)+' per unit')
  await lane.getByLabel('Acquisition basis',{exact:true}).selectOption('total')
  await lane.getByLabel('Duty-paid delivered order total ($)',{exact:true}).fill('20')
  await lane.getByRole('button',{name:'Assume $0 for blank optional costs'}).click()
  const profitRow=results.locator('dl > div').filter({hasText:'Net profit on order'})
  await expect(profitRow.locator('dd')).toHaveText(money(balance-20))
  return {assumedDeliveredUSD:20,assumedOtherSellingCostsUSD:0,assumedAdRate:0,proceedsBeforeAcquisitionUSD:balance,scenarioProfitUSD:Math.round(100*(balance-20))/100}
}
async function checkLink(result,figures,view) {
  assert.match(result.title,/\bTFT\b|ST7789/i,'A linked product must be identified by model')
  assert.doesNotMatch(result.title,/^www\.|^https?:|OLED/i)
  const ask=figures.find(r=>r.priceRole==='merchant-retail-ask' && r.currency==='USD' && Number(r.amount)>0
    && new URL(r.recordUrl).hostname.endsWith('adafruit.com') && new URL(r.recordUrl).pathname==='/product/4313'
    && /TFT|ST7789/i.test(r.variant))
  assert.ok(ask,'Expected a one-unit offer from the requested product page')
  await expect(view.getByRole('heading',{name:result.title,exact:true})).toBeVisible()
  await expect(view.getByRole('table',{name:'Product data'})).toContainText(ask.value)
}
function checkTrends(result,figures) {
  const section=result.sections.find(s=>s.title==='Product and demand')
  const ranks=figures.filter(r=>r.unit==='chart rank' && (r.periodEnd||r.observationDate) && r.variant && r.recordLocator)
  const chinaDate=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(result.checkedAt))
  const published=ranks.filter(r=>section.paragraphs.some(p=>p.text.includes(r.variant) && p.citations.some(c=>c.url===r.recordUrl && c.date===String(r.periodEnd||r.observationDate).slice(0,10))))
  if (ranks.length) {
    assert.ok(published.length,'Ranked products must appear with source and observation date in the answer')
    assert.ok(published.every(r=>String(r.periodEnd||r.observationDate).slice(0,10)<=chinaDate))
    return
  }
  const failed=(result.sourceChecks||[]).filter(r=>r.url && (r.title||r.sourceName) && r.reason && r.checkedAt)
  assert.ok(failed.length,'An empty trend result must report an actual dated, named provider outcome')
  assert.match(section.text,/chart|rank|marketplace/i)
}
async function check(test) {
  const context = await browser.newContext({viewport:{width:test.id==='photo'?390:1366,height:900}, reducedMotion:'reduce'})
  try {
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', err=>errors.push(err.message))
    await page.goto(origin+'/#product-analyst')
    const lane = page.locator('.trade-lane')
    await expect(lane.getByRole('heading',{name:'TradeLane Analyst'})).toBeVisible()
    if(test.direction) await lane.getByRole('button',{name:test.direction,exact:true}).click()
    if(test.photo) {
      const photo = await context.request.get(test.photo)
      assert.ok(photo.ok(), 'The manufacturer photo must be available')
      await lane.getByLabel('Product photo',{exact:true}).setInputFiles({name:'product.jpg',mimeType:'image/jpeg',buffer:await photo.body()})
    } else if(test.pageText) {
      await lane.getByText('Paste text from a listing',{exact:true}).click()
      await lane.getByLabel('Page text',{exact:true}).fill(test.pageText)
    } else await lane.getByLabel('Product or question',{exact:true}).fill(test.query)
    const received = page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/tradelane/research')
    await lane.getByRole('button',{name:'Analyze',exact:true}).click()
    const posted = await received
    assert.equal(posted.status(),202)
    assert.equal(posted.request().postDataJSON().allowExternalAi,false)
    const job = await posted.json()
    let state
    await expect.poll(async()=>{
      state = await (await context.request.get(origin+'/api/jobs/'+job.id)).json()
      return state.status
    },{timeout:220000,intervals:[1500,3200,5000]}).toMatch(/^(done|error)$/)
    assert.equal(state.status,'done',state.error)
    const result=state.result, view=lane.getByRole('article',{name:'Product analysis'})
    await expect(view).toBeVisible()
    assert.deepEqual(result.sections.map(s=>s.title),headings)
    assert.equal(result.modelProvider,'free-sources')
    assert.ok(result.title && result.checkedAt)
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),'Viewport overflows')
    assert.deepEqual(errors,[])
    if(test.id==='tool') await expect(view.getByRole('table',{name:'Product data'})).toBeVisible()
    const figures=result.report.sections.flatMap(section=>(section.items||[])).filter(x=>x.value && x.recordUrl)
    const metrics=figures.filter(x=>x.priceRole || x.unit==='chart rank')
      .map(x=>({label:x.label,value:x.value,role:x.priceRole,url:x.recordUrl,date:x.observationDate||x.periodEnd||x.checkedAt}))
    const output={id:test.id,title:result.title,checkedAt:result.checkedAt,recommendation:result.recommendation,
      metrics,sections:result.sections,checks:result.sourceChecks,seed:result.calculatorInputs}
    await writeFile('test-results/tradelane-live-'+test.id+'.json',JSON.stringify(output,null,2))
    if(test.id==='card') {
      output.calculatorTest=await checkCard(result,figures,view,lane,context)
      await writeFile('test-results/tradelane-live-card.json',JSON.stringify(output,null,2))
    }
    if(test.id==='book') await checkBook(result,figures,view,context)
    if(test.id==='link') await checkLink(result,figures,view)
    if(test.id==='trend') {
      checkTrends(result,figures)
      const chart=result.report.trendRoundup
      if(chart?.records?.length || chart?.priorRecords?.length) {
        const table=view.getByRole('table',{name:/product rankings/i})
        await expect(table).toBeVisible()
        await expect(table.getByRole('columnheader',{name:'Rank & signal'})).toBeVisible()
      }
    }
    if(test.id==='paste') {
      assert.equal(result.title,'Blue ceramic mug')
      const seed=result.calculatorInputs
      assert.deepEqual([seed.quantity,seed.unitPrice,seed.freight,seed.sellingPrice],[2,5,7,25])
      await expect(view).toContainText('Known upfront subtotal: USD 21.00')
      assert.equal(seed.landedTotal,undefined,'Unknown additional import charges must stay outside a full landed total')
    }
    assert.deepEqual(errors,[])
    if(test.id==='tool'||test.id==='photo') await page.screenshot({path:'test-results/tradelane-live-'+test.id+'.png'})
    if(test.id==='tool') {
      const landed=figures.find(row=>row.priceRole==='merchant-delivered-landed-cost' && row.currency==='USD')
      if(landed) {
        assert.equal(result.calculatorInputs?.landedTotal,Number(landed.amount),'The current delivered quote must reach the worksheet')
        await view.getByRole('button',{name:'Send figures to calculator'}).click()
        await expect(lane.getByLabel('Duty-paid delivered order total ($)',{exact:true})).toHaveValue(String(Number(landed.amount)))
      }
    }
    console.log(test.id, result.title, result.recommendation, metrics.length,'metric records')
  } finally {await context.close()}
}
try {
  await mkdir('test-results',{recursive:true})
  const selected=cases.filter(c=>!process.argv.slice(2).length || process.argv.slice(2).includes(c.id))
  for(let i=0;i<selected.length;i+=2) {
    const group=await Promise.allSettled(selected.slice(i,i+2).map(check))
    for(const item of group) if(item.status==='rejected'){ console.error(item.reason);process.exitCode=1 }
  }
} finally {await browser.close()}
