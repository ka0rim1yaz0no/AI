import assert from 'node:assert/strict'
import {createServer} from 'node:http'
import {existsSync} from 'node:fs'
import {readFile,mkdir} from 'node:fs/promises'
import {resolve,sep,extname} from 'node:path'
import {chromium,expect} from '@playwright/test'

// A built application with transport fixtures to exercise consent and stop without external calls.
const dist=resolve(process.env.TRADELANE_TEST_DIST || 'dist')
const mime={'.woff2':'font/woff2','.css':'text/css','.js':'application/javascript','.html':'text/html','.svg':'image/svg+xml'}
const server=createServer(async(req,res)=>{
  try {
    const pathname=decodeURIComponent(new URL(req.url,'http://localhost').pathname)
    const path=resolve(dist,'.'+(pathname==='/'?'/index.html':pathname))
    if(!path.startsWith(dist+sep)) throw new Error('Outside build')
    const data=await readFile(path)
    res.writeHead(200,{'Content-Type':mime[extname(path)] || 'application/octet-stream'}).end(data)
  } catch {res.writeHead(404).end()}
})
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
const base='http://127.0.0.1:'+server.address().port
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
let browser
const ts='2026-12-08T18:00:00Z'
const evidence={url:'https://example.org/sale/42',title:'Fixture sale record',date:'2026-06-01',dateKind:'observed',old:true}
const checkout=(seller,price,shipping,total,rank)=>({
  seller,price,shipping,marketplace:seller,variant:'Test coffee press',packQuantity:1,country:'US',currency:'USD',condition:'New',
  recordUrl:`https://example.org/shop/${rank}`,recordLocator:'Exact product offer',checkedAt:ts,
  shippingDestination:'97201',deliveredPriceRank:rank,
  landedRecord:{status:'calculated',label:'Published delivered price',value:total,recordUrl:`https://example.org/cart/${rank}`,
    recordLocator:'Portland order total',calculationInputs:[{label:'Oregon sales tax',value:'No general sales tax',status:'sourced',
      recordUrl:'https://example.org/tax/oregon',recordLocator:'Oregon sales tax'}]},
})
const sellers=[checkout('Store Birch','USD 24.00','USD 3.00','USD 27.00',1),checkout('Store Cedar','USD 20.00','USD 11.00','USD 31.00',2)]
const sellerGroup={market:'United States',currency:'USD',variant:'Test coffee press',condition:'New',packQuantity:1,offers:sellers,
  deliveryComparison:'Delivered prices include freight and comparable tax.',deliveredPriceSpread:'USD 4.00'}
const otherItem={...checkout('Store Maple','USD 40.00','USD 1.00','USD 41.00',3),variant:'Test coffee press with case',
  alternativeBundle:true,deliveredPriceRank:null}
const otherGroup={...sellerGroup,variant:otherItem.variant,offers:[otherItem],deliveredPriceSpread:null,deliveryComparison:null}
const listingPrice={label:'Catalog item price',priceRole:'shop-catalog-price-reference',value:'USD 24.00',amount:'24',currency:'USD',
  status:'sourced',country:'US',variant:'Test coffee press',recordUrl:sellers[0].recordUrl,recordLocator:'Exact item in catalog',checkedAt:ts}
const productReport={title:'Test coffee press',direction:'CN_US',checkedAt:ts,sections:[{items:[listingPrice]}],investmentContext:{quantityAssumed:true},
  competitorAnalysis:{asOf:ts,sellerCount:3,summary:'Store Birch has the lowest verified delivered price at USD 27.00.',currencyGroups:[sellerGroup,otherGroup]}}
const result={
  title:'Test coffee press',recommendation:'Test small',kind:'tradelane',checkedAt:ts,modelProvider:'free-sources',cached:true,
  sections:[{title:'Recommendation',paragraphs:[{text:'Test small. Compare delivered offers.',citations:[]}]},
    {title:'Prices',paragraphs:[{text:'Completed transaction for this test fixture.',citations:[evidence]}]}],
  report:productReport,calculatorInputs:{name:'Test coffee press',unitPrice:20,quantity:2},
  sourceChecks:[{title:'Merchant',status:'Access blocked',reason:'HTTP 403',checkedAt:ts}],
}
const charts=Array.from({length:7},(_,i)=>({product:i===0?'Stainless stockpot':'Chart product '+(i+1),rank:i+1,
  category:'Kitchen',marketplace:'JD',platform:'Rank publisher',chartUrl:'https://example.org/chart/'+i,
  recordLocator:'$.items['+i+']',dateLocator:'$.asOf',dateProof:{day:'2026-12-09'},metric:'Category chart',
  signal:i===0?'4 two-hour affiliate sales':'',period:'Rolling two hours'}))
const trendResult={...result,title:'Physical products trending in China',report:{trendRoundup:{records:charts}},
  sections:[result.sections[0],{title:'Product and demand',paragraphs:[{text:'Long duplicated claim about Stainless stockpot.',
    citations:[{url:charts[0].chartUrl}]},{text:'A separate observation from the analyst.',citations:[]}]},
    ...['Prices','Landed cost and profit','Competition and risks','Next steps'].map(title=>({title,text:'Data for this section.'}))]}
try {
  browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH || (existsSync(chrome)?chrome:undefined)})
  await mkdir('test-results',{recursive:true})
  const context=await browser.newContext({viewport:{width:1360,height:900},colorScheme:'light',reducedMotion:'reduce'})
  const page=await context.newPage(), errors=[], submissions=[], cancelled=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.setDefaultTimeout(10000)
  let hold=false, reply=result
  await context.route('**/api/**',async route=>{
    const req=route.request(),url=new URL(req.url())
    let json={}
    if(url.pathname==='/api/status')json={ready:true}
    if(url.pathname==='/api/chats')json={chats:[]}
    if(url.pathname==='/api/reports')json={reports:[]}
    if(url.pathname==='/api/tradelane/config')json={openaiAvailable:true,sourceAudit:{checkedAt:ts,scope:'Test connections.',results:[{id:'fixture',title:'Access test',url:evidence.url,status:'Access blocked (HTTP 403)'}]}}
    if(url.pathname==='/api/tradelane/sources')json={sources:[{id:'fixture',title:'Fixture source',url:evidence.url,role:'Marketplace reference',access:'Public',reviewedOn:'2026-06-01'}]}
    if(url.pathname==='/api/tradelane/research'){
      submissions.push(req.postDataJSON());json={id:'job-'+submissions.length}
    }
    if(url.pathname.startsWith('/api/jobs/'))json=hold?{status:'running'}:{status:'done',result:reply}
    if(req.method()==='DELETE'){cancelled.push(url.pathname);json={status:'stopped'}}
    await route.fulfill({json})
  })
  await page.goto(base+'/#product-analyst')
  await expect(page.getByRole('heading',{name:'TradeLane Analyst'})).toBeVisible()
  await page.evaluate(()=>document.fonts.ready)
  assert(await page.evaluate(()=>document.fonts.check('700 32px "TL Barlow Condensed"') && document.fonts.check('400 15px "TL IBM Plex Sans"')))
  await page.screenshot({path:'test-results/AISSISTLY-tradelane-desktop.png'})
  await page.getByRole('button',{name:'What to sell with $2,000'}).click()
  await expect(page.getByLabel('Budget in USD (optional)')).toHaveValue('2000')
  await page.getByLabel('Product or question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(page.getByRole('article',{name:'Product analysis'})).toContainText('Cached research')
  assert.equal(submissions[0].allowExternalAi,false)
  assert.equal(submissions[0].budget,2000)
  const data=page.getByRole('table',{name:'Product data'})
  await expect(data.getByRole('row',{name:/Destination retail asking price/}).getByText('USD 24.00',{exact:true})).toBeVisible()
  await expect(data.getByRole('row',{name:/Supplier item price/})).not.toContainText('USD 24.00')
  await expect(page.getByRole('table',{name:'Visible seller prices'})).toHaveCount(0)
  await expect(page.getByText('Completed transaction for this test fixture.',{exact:true})).toBeHidden()
  await page.getByText('Analysis notes and sources',{exact:true}).click()
  await expect(page.locator('.tl-citations')).toContainText('observed Jun 1, 2026 · Older than 90 days')
  await expect(page.getByRole('link',{name:'Fixture sale record'})).toHaveAttribute('href',evidence.url)
  const competitors=page.getByRole('region',{name:'Competitor analysis'})
  const offers=competitors.getByRole('table',{name:'Competitor offers'})
  await expect(offers).toBeVisible()
  await expect(offers.getByRole('columnheader',{name:'Shipping & tax'})).toBeVisible()
  const birch=offers.getByRole('row',{name:/Store Birch/})
  const cedar=offers.getByRole('row',{name:/Store Cedar/})
  await expect(birch).toContainText('USD 27.00')
  await expect(birch).toContainText('Lowest delivered price')
  await expect(birch).toContainText('Oregon sales tax · No general sales tax')
  await expect(cedar).not.toContainText('Lowest delivered price')
  await expect(offers.getByRole('row',{name:/Store Maple/})).toHaveCount(0)
  await competitors.getByRole('button',{name:'Other variants'}).click()
  await expect(offers.getByRole('row',{name:/Store Maple/})).toBeVisible()
  await expect(birch).toHaveCount(0)
  await competitors.getByRole('button',{name:'Matching offers'}).click()
  await birch.getByRole('button',{name:/View evidence for Store Birch/}).click()
  await expect(offers.getByRole('link',{name:'Open original listing'})).toHaveAttribute('href',sellers[0].recordUrl)
  await page.getByRole('button',{name:'Send figures to calculator'}).click()
  await expect(page.getByRole('tab',{name:'Landed cost',exact:true})).toHaveAttribute('aria-selected','true')
  await expect(page.getByRole('textbox',{name:'Product name',exact:true})).toHaveValue('Test coffee press')
  await page.getByRole('tab',{name:'Analyst',exact:true}).click()
  const png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO4G+ioAAAAASUVORK5CYII=','base64')
  await page.getByLabel('Product photo',{exact:true}).setInputFiles({name:'sample.png',mimeType:'image/png',buffer:png})
  await page.getByLabel('Follow-up question').fill('Check this photo and my listing')
  await page.getByText('Paste text from a listing',{exact:true}).click()
  await page.getByLabel('Page text',{exact:true}).fill('A merchant description.')
  await page.getByRole('checkbox',{name:/Use OpenAI for this question/}).check()
  hold=true
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(page.getByRole('status')).toContainText('Checking product records')
  await page.getByRole('button',{name:'Stop',exact:true}).click()
  await expect.poll(()=>cancelled).toContain('/api/tradelane/jobs/job-2')
  await expect(page.getByRole('status')).toContainText('Research stopped')
  assert.equal(submissions.length,2)
  assert.equal(submissions[1].allowExternalAi,true)
  assert.equal(submissions[1].previousJobId,'job-1')
  assert.match(submissions[1].image,/^data:image\/png;base64,/)
  assert.match(submissions[1].query,/A merchant description\./)
  await expect(page.getByRole('checkbox',{name:/Use OpenAI for this question/})).not.toBeChecked()
  await page.getByRole('button',{name:'USA → China',exact:true}).click()
  await expect(page.getByRole('article',{name:'Product analysis'})).toHaveCount(0)
  await page.getByRole('tab',{name:'Find sources'}).click()
  await page.getByLabel('Product in English').fill('test coffee & tea')
  await expect(page.getByRole('link',{name:'eBay sold items'})).toHaveAttribute('href',/LH_Sold=1&LH_Complete=1&_nkw=test%20coffee%20%26%20tea/)
  await page.getByText(/Directory access checks/).click()
  await expect(page.locator('.tl-checks')).toContainText('HTTP 403')
  await expect(page.getByRole('link',{name:'Fixture source'})).toBeVisible()
  await page.getByRole('tab',{name:'Market & rules'}).click()
  await expect(page.getByRole('heading',{name:'Selling trends in China'})).toBeVisible()
  await expect(page.getByRole('link',{name:/USPS Notice 123/})).toBeVisible()
  await page.setViewportSize({width:360,height:800})
  await page.emulateMedia({colorScheme:'dark'})
  await page.getByRole('tab',{name:'Analyst',exact:true}).click()
  assert.equal(await page.locator('.trade-lane').evaluate(el=>getComputedStyle(el).colorScheme),'dark')
  for(const tab of ['Analyst','Landed cost','Market & rules','Find sources']){
    await page.getByRole('tab',{name:tab,exact:true}).click()
    await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  }
  await page.getByRole('tab',{name:'Analyst',exact:true}).click()
  await page.screenshot({path:'test-results/AISSISTLY-tradelane-phone.png',fullPage:true})
  hold=false;reply=trendResult
  await page.getByRole('button',{name:'Best product trends'}).click()
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  const table=page.getByRole('table',{name:'Dated product rankings'})
  await expect(table.getByRole('row')).toHaveCount(7)
  await expect(table.getByRole('rowheader',{name:'Stainless stockpot'})).toBeVisible()
  const first=table.getByRole('row',{name:/Stainless stockpot/})
  await expect(first).toContainText('4 two-hour affiliate sales')
  await expect(first).toContainText('Dec 9, 2026')
  await expect(first.getByRole('link',{name:'Rank publisher'})).toHaveAttribute('href',charts[0].chartUrl)
  await first.getByText('View evidence').click()
  await expect(first).toContainText('$.items[0]')
  await expect(page.getByText('Long duplicated claim about Stainless stockpot.')).toHaveCount(0)
  await expect(page.getByText('A separate observation from the analyst.')).toBeVisible()
  await page.getByRole('button',{name:'Show all 7 products'}).click()
  await expect(table.getByRole('row')).toHaveCount(8)
  assert.equal(await page.locator('.tl-answer-section h3').count(),6)
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  await page.getByRole('button',{name:'New topic'}).click()
  reply={...result,report:{...productReport,competitorAnalysis:{
    asOf:ts,sellerCount:1,summary:'One current offer verified. A seller ranking needs another matching offer.',
    currencyGroups:[{...sellerGroup,offers:[{...sellers[0],deliveredPriceRank:null}],deliveredPriceSpread:null,
      deliveryComparison:'A delivered-price ranking needs complete costs from two sellers.'}],
  }}}
  await page.getByLabel('Product or question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(offers).toBeVisible()
  await expect(offers).not.toContainText('Lowest delivered price')
  await expect(competitors).toContainText('1 verified seller')
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  await page.getByRole('button',{name:'New topic'}).click()
  reply={...result,report:{...productReport,competitorAnalysis:null,
    evidenceConflicts:[{id:'duty-1',material:true,status:'unresolved',label:'Base duty rate',
      reason:'Two different rates for the same entry.',records:[{value:'8%',recordUrl:'https://example.org/tariff/1',sourceName:'Tariff record one'},
        {value:'12%',recordUrl:'https://example.org/tariff/2',sourceName:'Tariff record two'}]}],
    costSourceChecks:[{sourceName:'Seller marketplace',status:'requires-approved-api',reason:'A seller lookup needs API access.',
      url:'https://example.org/merchant',checkedAt:ts}]}}
  await page.getByLabel('Product or question',{exact:true}).fill('Test coffee press')
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await expect(competitors).toContainText('No current seller offer matched this product.')
  await expect(offers).toHaveCount(0)
  const conflict=page.getByRole('complementary',{name:'Conflicting figures'})
  await expect(conflict).toBeVisible()
  await conflict.getByText('Base duty rate',{exact:true}).click()
  await expect(conflict.getByRole('link',{name:'Tariff record one'})).toHaveAttribute('href','https://example.org/tariff/1')
  await expect(conflict.getByRole('link',{name:'Tariff record two'})).toHaveAttribute('href','https://example.org/tariff/2')
  await competitors.getByText('Source checks (1)',{exact:true}).click()
  await expect(competitors.getByText('Requires approved API',{exact:true})).toBeVisible()
  assert.deepEqual(errors,[])
  console.log('PASS TradeLane desktop, mobile dark mode, fonts, free default, follow-up, consent, citation age, cancel, calculator, both routes, directory, and two-, one- and zero-seller coverage.')
} finally {await browser?.close();await new Promise(resolve=>server.close(resolve))}
