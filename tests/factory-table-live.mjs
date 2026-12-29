import {chromium,expect} from '@playwright/test'
import {existsSync} from 'node:fs'
import {mkdir} from 'node:fs/promises'

const [base,query='baby wipes']=process.argv.slice(2)
if (!base || !/^https:\/\//.test(base)) throw new Error('Provide the live HTTPS site')
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH || (existsSync(chrome)?chrome:undefined)})
try {
  const context=await browser.newContext({viewport:{width:1360,height:960},reducedMotion:'reduce',colorScheme:'light'})
  const page=await context.newPage()
  const errors=[]
  let reportState='pending'
  page.on('pageerror',e=>{errors.push(e.message);console.error(e.message.slice(0,180))})
  page.on('response',async response=>{
    if(!response.url().includes('/api/')) return
    if(response.status()>=400) console.error('API failure',new URL(response.url()).pathname.split('/')[2],response.status())
    if(response.url().includes('/api/jobs/')) {
      const reply=await response.json().catch(()=>null)
      if(reply?.status==='error') {
        reportState='error'
        errors.push('Research job failed')
        console.error('Research error',reply.error?.slice(0,160))
      }
      if(reply?.status==='done') {
        reportState='done'
        const report=reply.result?.report || {}
        console.log('Report complete',report.priceSearch?.query)
      }
    }
  })
  await page.goto(new URL('/#product-analyst',base).href)
  await page.getByLabel('Product or question',{exact:true}).fill(query)
  const pricing=page.waitForResponse(r=>r.url().endsWith('/api/product-prices') && r.status()===200,{timeout:90000})
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  const result=await (await pricing).json()
  const storeMode=process.argv.includes('--stores')
  const aliMode=process.argv.includes('--aliexpress')
  if(aliMode) {
    await expect.poll(()=>reportState,{timeout:100000}).not.toBe('pending')
    expect(reportState).toBe('done')
  }
  const row=page.getByRole('row').filter({has:page.getByRole('rowheader',{name:aliMode?'AliExpress listings':storeMode?'China stores':'Factory price & MOQ',exact:true})}).last()
  await expect(row).toBeVisible({timeout:100000})
  const pricingInfo=result.manufacturers?.directPricing
  const listing=[...(pricingInfo?.offers||[]),...(pricingInfo?.guides||[])][0]
  if (aliMode) {
    const {listings,priceReferences=[],storefrontOffers=[],linkChecks}=result.supplier
    const first=storefrontOffers[0] || listings[0] || priceReferences.find(item=>!item.conflict)
    expect(first,'Need at least one listing or a dated price observation').toBeTruthy()
    const eligible=storefrontOffers.length ? storefrontOffers : listings.length ? listings : priceReferences.filter(item=>!item.conflict)
    expect(first.price).toBe(Math.min(...eligible.map(item=>item.price)))
    expect(first.url).toMatch(/^https:\/\/www\.aliexpress\.(com|us)\/item\/\d+\.html/)
    expect(['dead','invalid']).not.toContain(linkChecks[first.url]?.linkStatus)
    await expect(row.getByRole('link',{name:first.title,exact:true}).first()).toHaveAttribute('href',first.url)
    await expect(row).toContainText('$'+first.price.toFixed(2))
    if(first.newShopper) await expect(row).toContainText('New shopper offer')
    if(first.shipping===0) await expect(row).toContainText('Free shipping to '+first.city)
    console.log('AliExpress',query,first.price,first.url,linkChecks[first.url]?.linkStatus)
    for(const reference of priceReferences) {
      await expect(row.locator('a[href="'+reference.referenceUrl+'"]')).toHaveCount(1)
      expect(reference.priceDate || reference.pageDate).toBeTruthy()
    }
  } else if (listing && !storeMode) {
    await expect(row.getByRole('rowheader')).toHaveText('Factory price & MOQ')
    await expect(row.locator('a').filter({hasText:listing.title}).first()).toHaveAttribute('href',listing.url)
    if(listing.minOrderQuantity && listing.minimumBasis!=='price-tier'){
      await expect(row).toContainText('MOQ '+listing.minOrderQuantity.toLocaleString('en-US'))
    }
  } else if(storeMode) {
    const stores=row.getByRole('list',{name:'Store offers'})
    await expect(stores).toBeVisible()
    const items=stores.getByRole('listitem')
    const sellers=new Set()
    for (const item of await items.all()){
      const href=await item.getByRole('link').first().getAttribute('href')
      const offer=[result.supplier,...result.competitors].flatMap(m=>m.listings || []).find(o=>o.url===href)
      expect(offer).toBeTruthy()
      const entry=result.chinaStores.listings.find(r=>r.url===href)
      expect(entry.storeLocation.country).toEqual('CN')
      await expect(item.getByRole('link',{name:'Mainland China location'})).toHaveAttribute('href',entry.storeLocation.recordUrl)
      if(entry.priceWithTax!=null){
        await expect(row).toContainText('$'+Number(entry.priceWithTax).toFixed(2))
        await expect(item).toContainText('shipping $'+Number(entry.shippingEstimate).toFixed(2))
        await expect(item).toContainText('sales tax $'+Number(entry.salesTax).toFixed(2))
        if(entry.deliveredEstimate!=null){
          expect(entry.dutyTreatment).toBe('included')
          expect(entry.deliveredEstimate).toEqual(entry.priceWithTax)
          await expect(item).toContainText('Duty included in the quoted price.')
          await expect(row).toContainText('Lowest delivered estimate')
        } else if(entry.dutyTreatment==='domestic-conditional'){
          await expect(item.getByRole('link',{name:'US stock'})).toHaveAttribute('href',entry.dutyEvidence.stockUrl)
        } else if(entry.dutyTreatment==='checkout'){
          await expect(item).toContainText('Duty included at checkout.')
        } else {
          await expect(item).toContainText('Duty not confirmed.')
        }
        if(entry.dutyEvidence){
          const label=entry.dutyEvidence.basis==='service'?'Delivery option':'Shipping policy'
          await expect(item.getByRole('link',{name:label,exact:true})).toHaveAttribute('href',entry.dutyEvidence.recordUrl)
        }
        await item.getByText('View evidence').click()
        if(entry.categoryEvidence) await expect(item.getByRole('link',{name:'Brand guide'})).toHaveAttribute('href',entry.categoryEvidence.recordUrl)
        if(entry.storeLocation.companyUrl) await expect(item.getByRole('link',{name:'Company in China'})).toHaveAttribute('href',entry.storeLocation.companyUrl)
        await expect(item.getByRole('link',{name:entry.taxEvidence.sourceName})).toHaveAttribute('href',entry.taxEvidence.recordUrl)
        await item.getByText('View evidence').click()
      }
      await expect(item).toContainText(offer.seller || new URL(href).hostname.replace(/^www\./,''))
      await expect(item).toContainText('$'+Number(offer.price).toFixed(2))
      sellers.add(offer.seller || new URL(href).hostname)
    }
    expect(sellers.size).toEqual(await items.count())
    expect(sellers.size).toBeGreaterThan(0)
    expect(sellers.size).toBeLessThanOrEqual(3)
    expect(result.chinaStores.quotedCount).toBeGreaterThan(0)
    if(process.argv.includes('--require-duty')){
      expect(result.chinaStores.listings[0].deliveredEstimate).toBeGreaterThan(0)
      expect(result.chinaStores.dutySearch.completed).toBeGreaterThan(0)
      const prices=result.chinaStores.listings.map(r=>r.deliveredEstimate).filter(Number.isFinite)
      expect(result.chinaStores.listings[0].deliveredEstimate).toEqual(Math.min(...prices))
    }
    console.log('Checked store links',await stores.getByRole('link').evaluateAll(links=>links.map(link=>link.href)))
  }
  if (!storeMode && !aliMode){
    const summary=row.getByText(/Marketplace checks \(5\)/)
    await summary.click()
    for(const name of ['Shopify','Amazon','eBay','TikTok Shop','Etsy']){
      await expect(row.getByRole('link',{name:'Search '+name,exact:true})).toBeVisible()
    }
  }
  await mkdir('test-results',{recursive:true})
  for (const width of [1360,390]){
    await page.setViewportSize({width,height:960})
    await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true)
    const plan=page.locator('.buying-plan').last()
    if(await plan.isVisible()){
      await plan.screenshot({path:'test-results/plan-'+query.replace(/[^a-z0-9]/gi,'-')+'-'+width+'.png'})
      if(width===1360) console.log('Plan', (await plan.innerText()).replace(/\s+/g,' ').slice(0,220))
    }
    // Keep the entire expanded row in the viewport for the element screenshot.
    // Chromium can otherwise paint offscreen fixed controls into a tall crop.
    const height=Math.ceil((await row.boundingBox()).height)+300
    if(height>960) await page.setViewportSize({width,height})
    await row.screenshot({path:'test-results/AISSISTLY-'+(aliMode?'alisearch':'factory')+'-'+query.replace(/[^a-z0-9]/gi,'-')+'-'+width+'.png',timeout:10000})
  }
  console.log(query, (await row.innerText()).slice(0,1050))
  expect(errors).toEqual([])
} finally {await browser.close()}
