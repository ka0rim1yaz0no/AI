import {chromium,expect} from '@playwright/test'
import {existsSync} from 'node:fs'
import {mkdir} from 'node:fs/promises'
import assert from 'node:assert/strict'

const base=process.argv[2]
if(!base?.startsWith('https://'))throw Error('Supply the live HTTPS app')
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||(existsSync(chrome)?chrome:undefined)})
try {
  const page=await browser.newPage({viewport:{width:1360,height:920},reducedMotion:'reduce',colorScheme:'light'})
  const errors=[], requests=[],expansions=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.on('request',r=>{
    if(r.url().endsWith('/api/product-prices'))requests.push(r.postDataJSON())
    if(r.url().endsWith('/api/manufacturer-alternatives')){
      const body=r.postDataJSON()
      assert.equal(body.query,requests.at(-1).query)
      assert.deepEqual(Object.keys(body).filter(k=>!['query','refresh','orderQuantity','deliveryDestination'].includes(k)),[])
      expansions.push(body)
    }
    if(r.url().endsWith('/api/tradelane/research'))assert.equal(r.postDataJSON().allowExternalAi,false)
  })
  await page.goto(base+'/#product-analyst')
  await mkdir('test-results',{recursive:true})
  const ask=async (question,first)=>{
    await page.getByLabel(first?'Product or question':'Follow-up question',{exact:true}).fill(question)
    const job=page.waitForResponse(async res=>res.url().includes('/api/jobs/') && (await res.json().catch(()=>({}))).status==='done',{timeout:130000})
    await page.getByRole('button',{name:'Analyze',exact:true}).click()
    const {result}=await (await job).json()
    const details=result.report?.priceSearch
    console.log('Job complete',details)
    const region=page.getByRole('region',{name:'Latest research result'})
    const panel=region.locator('.buying-plan')
    await expect(panel).toBeVisible({timeout:30000})
    assert.equal(requests.at(-1).query,details.query)
    for(const key of ['budget','salePrice','targetMargin','otherCost','sellingFeePercent']) assert.equal(requests.at(-1)[key],undefined)
    return {panel,details,region}
  }
  const factorySearch=async({panel,region},name)=>{
    const factory=panel.getByRole('region',{name:'China manufacturer search'})
    await expect(factory).toHaveAttribute('aria-busy','false',{timeout:40000})
    await expect(factory).toContainText('$10.50 / unit')
    await expect(factory).toContainText('97201')
    await expect(factory).not.toContainText('Extra searches couldn’t finish')
    await expect(factory).toContainText('additional searches completed')
    const row=region.getByRole('row',{name:/China manufacturer search/})
    await expect(row).toContainText('$10.50 per unit')
    console.log('Factory search',await factory.innerText(),'\nTable row',await row.innerText())
    await factory.screenshot({path:'test-results/factory-live-'+name+'.png'})
    assert.ok(expansions.length)
    assert.equal(expansions.at(-1).orderQuantity,1)
  }
  if(process.argv[3]==='followup'){
    const first=await ask('packing cubes',true)
    assert.equal(first.details.query,'packing cubes')
    const withLimit=await ask('Find a cheaper China manufacturer under $10.50 delivered',false)
    assert.equal(withLimit.details.query,'packing cubes')
    assert.equal(withLimit.details.deliveredLimit,10.5)
    await factorySearch(withLimit,'followup')
    await withLimit.region.getByRole('row',{name:/China manufacturer search/}).screenshot({path:'test-results/factory-live-row.png'})
    assert.deepEqual(errors,[])
    console.log('PASS new delivered ceiling in a follow-up',expansions)
  }else if(process.argv[3]==='limit'){
    const product=process.argv[4]||'packing cubes'
    const prefix=product==='packing cubes'?'':product.toLowerCase().replace(/[^a-z0-9]+/g,'-')+'-'
    const check=await ask(product+' under $10.50 delivered to Portland 97201',true)
    assert.equal(check.details.query,product)
    assert.equal(check.details.deliveredLimit,10.5)
    await factorySearch(check,prefix+'limit')
    await page.setViewportSize({width:390,height:900})
    await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
    await factorySearch(check,prefix+'phone')
    assert.deepEqual(errors,[])
    console.log('PASS standalone delivered limit',expansions)
  }else{
  const {panel,details,region}=await ask('How much profit if I sell packing cubes for $25 with 12% selling fees and $4 outbound shipping at a 30% margin?',true)
  assert.equal(details.query,'packing cubes')
  await expect(panel.getByLabel('Margin (%)')).toHaveValue('30')
  await expect(panel.locator('.bp-insight')).toContainText('$17.50')
  const cost=Number((await panel.locator('.bp-leadline strong').innerText()).replace(/[$,]/g,''))
  await expect(region.locator('.tl-answer-section').first()).toContainText('$17.50')
  console.log('Recommendation',await region.locator('.tl-answer-section').first().innerText())
  console.log('Activity',await panel.locator('.bp-activity').allTextContents())
  assert.equal(details.sellingFeePercent,12)
  assert.equal(details.otherCost,4)
  await expect(panel.locator('.bp-insight')).toContainText('$'+Math.abs(17.5-cost-4-3).toFixed(2))
  const hasDelivery=await panel.locator('.bp-charges').count()
  const amount=hasDelivery?25-cost-4-3:17.5-cost-4-3
  await expect(panel.getByRole('region',{name:'Buying limits'})).toContainText('$10.50')
  if(amount<0)await factorySearch({panel,region},'margin')
  await expect(region.getByRole('row',{name:/Resale scenario/})).toContainText('$'+Math.abs(amount).toFixed(2))
  if(hasDelivery && amount<0)await expect(panel.locator('.bp-insight')).toContainText('-$'+Math.abs(amount).toFixed(2))
  console.log('Market', (await panel.locator('.bp-research').innerText()).slice(0,470))
  await panel.screenshot({path:'test-results/plan-live-goal.png'})
  await region.scrollIntoViewIfNeeded()
  await page.screenshot({path:'test-results/plan-live-page.png'})
  console.log('Scenario',cost, (await panel.locator('.bp-insight').innerText()).slice(0,185))
  const second=await ask('What if I sell it for $29 with a 10% fee?',false)
  assert.equal(second.details.query,'packing cubes')
  assert.equal(second.details.otherCost,4)
  assert.equal(second.details.sellingFeePercent,10)
  await expect(second.panel.getByLabel('Margin (%)')).toHaveValue('30')
  await expect(second.panel.locator('.bp-insight')).toContainText('$20.30')
  await expect(second.panel.locator('.bp-insight')).toContainText('$2.90')
  await page.setViewportSize({width:390,height:900})
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
  await page.setViewportSize({width:390,height:Math.ceil((await second.panel.boundingBox()).height)+350})
  await second.panel.screenshot({path:'test-results/plan-live-followup.png'})
  const third=await ask('Set my selling fee to 0%',false)
  assert.equal(third.details.query,'packing cubes')
  assert.equal(third.details.salePrice,29)
  assert.equal(third.details.otherCost,4)
  assert.equal(third.details.sellingFeePercent,0)
  await expect(third.panel.getByRole('region',{name:'Buying limits'})).toContainText('$16.30')
  await expect(third.panel.getByLabel('Margin (%)')).toHaveValue('30')
  console.log('PASS follow-up',requests)
  assert.deepEqual(errors,[])
  }
} finally {await browser.close()}
