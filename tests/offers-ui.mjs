import {expect} from '@playwright/test'

export async function checkSupplierOffers(page) {
  await page.getByRole('button',{name:'New chat',exact:true}).click()
  const day=new Date().toISOString().slice(0,10)
  const expiry=new Date(Date.now()+7*86400000).toISOString().slice(0,10)
  const header='platform,variant,seller_or_manufacturer,marketplace_country,permission_scope,price_basis,pricing_currency,wholesale_price,pack_quantity,moq,bulk_tier,source_locator,capture_time,effective_end'
  const csv=[header,...['Fixture Mill A','Fixture Mill B','Fixture Mill C'].map((seller,index)=>
    ['Made-in-China','Precision clamp X2',seller,'CN','own quote','supplier quote','USD',12+index,6,12,'12-60','QUOTE-'+index,day,expiry].join(','))].join('\n')
  await page.getByRole('textbox',{name:'Product or question'}).fill('Compare these supplier quotations.')
  await page.getByLabel('Product photo').setInputFiles({name:'AISSISTLY-offers.csv',mimeType:'text/csv',buffer:Buffer.from(csv)})
  await page.getByRole('button',{name:'Analyze product'}).click()
  const table=page.getByRole('table',{name:'Supplier and marketplace offers'})
  await expect(table).toBeVisible({timeout:30000})
  await expect(table.getByRole('row')).toHaveCount(4)
  const first=table.getByRole('row').nth(1)
  await expect(first).toContainText('USD 2.00')
  await expect(first).toContainText('USD 24.00 for 12 units')
  await first.locator('summary',{hasText:'View evidence'}).click()
  await expect(first.locator('.ec-evidence-record')).toContainText('QUOTE-0')
  await page.reload()
  await expect(table).toBeVisible()
  await page.setViewportSize({width:390,height:844})
  await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(0)
  await page.getByRole('button',{name:'Open product report'}).last().click()
  const opp=page.locator('.ec-panel').filter({has:page.locator('summary').filter({hasText:/^Opportunity score/})}).first()
  await opp.locator(':scope > summary').click()
  await opp.locator('summary').filter({hasText:/^Demand/}).click()
  await opp.getByLabel('Demand weight',{exact:true}).fill('25')
  await page.getByRole('button',{name:'Save report',exact:true}).click()
  await expect(page.locator('.toast')).toContainText('Saved report')
  await page.setViewportSize({width:1440,height:900})
}
