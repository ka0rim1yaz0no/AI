import {chromium,expect} from '@playwright/test'
import {existsSync} from 'node:fs'
import assert from 'node:assert/strict'

const origin=process.argv[2]
assert.match(origin,/^https:\/\//)
const chrome='C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH||(existsSync(chrome)?chrome:undefined)})
try{
  const mobile=process.env.MOBILE==='1'
  const page=await browser.newPage({viewport:mobile?{width:390,height:860}:{width:1366,height:940},reducedMotion:'reduce'})
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  page.on('request',req=>{
    if(new URL(req.url()).pathname==='/api/tradelane/research')assert.equal(req.postDataJSON().allowExternalAi,false)
  })
  const product=process.argv[3]||'FNIRSI HS-02A-B'
  const section=page.getByRole('region',{name:'Latest research result'})
  const dropdown=section.getByRole('combobox',{name:'AliExpress lowest price by seller'})
  const inline=section.getByRole('combobox',{name:'Compare AliExpress item prices'})
  const refresh=section.getByRole('button',{name:/Refresh marketplace prices/})
  const watch=()=>page.waitForResponse(r=>r.url().endsWith('/api/product-prices'),{timeout:90000})
  async function inspect(res,label){
    const body=await res.json()
    console.log(label,res.status(),body.supplier?.liveOptions?.length,'SKU records',body.supplier?.marketListings?.length,'ads')
    await expect(refresh).toBeEnabled({timeout:18000})
    await expect(dropdown).toBeVisible({timeout:7000})
    const rows=await dropdown.locator('option').allTextContents()
    console.log(label,rows.length,rows.slice(0,5))
    const offers=[...(body.supplier?.liveOptions||[]),...(body.supplier?.variantChecks||[])]
    const links=await dropdown.locator('option').evaluateAll(items=>items.map(item=>item.value))
    const selected=links.map(link=>offers.find(row=>row.url+'?sku_id='+row.sku===link))
    if(label==='initial')console.log('Current offers',JSON.stringify(selected.map(r=>r&&[r.store,r.variant,r.price,r.countryShipping,r.stateTaxRule?.amount,r.dutyIncluded,r.newShopper])),
      'Unavailable',body.supplier?.unavailableOptions?.length||0,'ZIP',body.supplier?.chinaSourcing?.postalCode)
    if(process.env.REQUIRE_FIVE==='1'){
      assert.equal(body.supplier.chinaSourcing.postalCode,'97201')
      assert.equal(rows.length,5)
      assert.ok(selected.every(r=>r&&/HS-02A-B\b/i.test(r.variant)&&/US plug/i.test(r.variant)&&r.shipsFrom==='China'))
      assert.equal(new Set(selected.map(r=>r.store)).size,5)
      assert.ok(selected.every((r,i)=>!r.newShopper||/New shoppers only/.test(rows[i])))
      if(process.env.CHECK_DUTY==='1'){
        console.log('Duty checks',label,body.customs?.edition,body.supplier.deliverySearch?.skuIdsSearched,'indexed SKUs')
        for(const r of selected){
          const q=r.dutyReview
          console.log(r.store,q?.status,q?.publicCheck,q?.hts,q?.duty,q?.withDuty)
          assert.equal(q?.sku,r.sku)
          assert.equal(q?.sourceUrl,r.url+'?sku_id='+r.sku)
          assert.equal(q?.seller,r.store)
          assert.equal(q?.postalCode,'97201')
          assert.equal(q?.price,r.price)
          assert.equal(q?.service,r.shippingMethod)
          assert.equal(q?.priceBasis,r.priceBasis)
          if(q?.withDuty!=null){
            assert.equal(q.shipping,r.countryShipping)
            assert.equal(q.tax,r.stateTaxRule.amount)
            assert.equal(q.hts,'8515.11.00.00')
            assert.equal(q.duty,q.status==='included'?0:q.components.reduce((sum,c)=>sum+Math.round(100*c.amount),0)/100)
            assert.equal(Math.round(q.withDuty*100),Math.round((q.price+q.shipping+q.tax+q.duty)*100))
            if(q.status==='unknown')await expect(section.locator('.ali-item-inline .ali-same-option')).toContainText('Est. total $'+q.withDuty.toFixed(2))
          }
        }
      }
    }
    await expect(inline.locator('option')).toHaveCount(rows.length)
    assert.ok(rows.length>1,label+' lost alternatives')
  }
  await page.goto(origin+'/#product-analyst')
  await page.getByLabel('Product or question',{exact:true}).fill(product)
  const start=watch()
  await page.getByRole('button',{name:'Analyze',exact:true}).click()
  await inspect(await start,'initial')
  await expect(page.getByLabel('Follow-up question',{exact:true})).toBeVisible({timeout:90000})
  const choice=await dropdown.locator('option').nth(1).getAttribute('value')
  await dropdown.selectOption({value:choice})
  await expect(inline).toHaveValue(choice)
  const update=watch()
  await refresh.click()
  await page.waitForTimeout(250)
  const stayed=await dropdown.isVisible()&&await inline.isVisible()
  console.log('Both selectors visible during refresh',stayed)
  await inspect(await update,'refreshed')
  const retained=await dropdown.inputValue()===choice&&await inline.inputValue()===choice
  console.log('Retained selection',retained)
  const reloaded=watch().catch(()=>null)
  await page.reload()
  await expect(section).toBeVisible({timeout:12000})
  const res=await reloaded
  assert.ok(res,'Page reload did not recheck prices')
  await inspect(res,'reloaded')
  await expect(inline).toHaveValue(choice)
  await expect(dropdown).toHaveValue(choice)
  assert.ok(stayed&&retained)
  assert.deepEqual(errors,[])
  await inline.scrollIntoViewIfNeeded()
  await section.locator('.ali-item-inline').screenshot({path:'test-results/refresh-'+(mobile?'mobile':'desktop')+'.png'})
  if(process.env.REQUIRE_FIVE==='1'){
    const details=section.locator('.ali-item-inline .ali-unavailable')
    await expect(details.locator('summary')).toBeVisible()
    await details.locator('summary').click()
    const unavailable=details.locator('li')
    const first=unavailable.first()
    await expect(first).toBeVisible()
    await expect(first.locator('a').first()).toHaveAttribute('href',/^https:\/\/www\.aliexpress\.(?:us|com)\/item\/\d+\.html\?sku_id=\d+$/)
    await expect(first).toContainText(/HS-02A-B/i)
    console.log('Unavailable options visible after reload',await unavailable.count(),(await first.innerText()).replace(/\s+/g,' '))
    const [download]=await Promise.all([page.waitForEvent('download'),details.getByRole('button',{name:/offers as CSV/}).click()])
    const file='test-results/AISSISTLY-FNIRSI-'+(mobile?'mobile':'desktop')+'.csv'
    await download.saveAs(file)
    const {readFileSync}=await import('node:fs')
    const csv=readFileSync(file,'utf8')
    assert.equal(csv.trim().split(/\r?\n/).length,1+5+await unavailable.count())
    assert.ok(csv.includes('New shoppers only')&&csv.includes('Out of stock')&&csv.includes('97201'))
    await first.screenshot({path:'test-results/unavailable-'+(mobile?'mobile':'desktop')+'.png'})
    await details.locator('summary').click()
    const offer=dropdown.locator('option',{hasText:'New shoppers only'}).first()
    if(await offer.count()){
      const promo=await offer.getAttribute('value')
      await dropdown.selectOption({value:promo})
      await expect(inline).toHaveValue(promo)
      await expect(section.locator('.ali-item-inline')).toContainText('Excluded from regular prices')
    }
  }
  await page.getByRole('button',{name:'New topic',exact:true}).click()
  await page.reload()
  await expect(page.getByLabel('Product or question',{exact:true})).toBeVisible()
  await expect(section).toHaveCount(0)
  console.log('PASS seller refresh, reload and reset')
}finally{await browser.close()}
