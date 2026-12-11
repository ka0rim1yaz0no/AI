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
  {id:'makeup-wipes', query:'make up wipes', width:390},
  {id:'kitchen', query:'AeroPress Original 85A01'},
  {id:'card', query:'Nykthos, Shrine to Nyx THS #223 Simplified Chinese Near Mint'},
  {id:'book', query:'Fourth Wing'},
  {id:'paste', pageText:'Product: Blue ceramic mug\nQuantity: 2\nUnit price: USD 5\nFreight: USD 7\nInsurance: USD 1\nDuty: USD 2\nOther import fees: USD 1\nSelling price: USD 25'},
  {id:'repair', query:'eMoMo RemoP40LA'},
  {id:'link', query:'https://www.adafruit.com/product/4313', direction:'USA → China'},
  {id:'trend', query:'Which physical products are trending across different categories in China?'},
  {id:'newest', quick:'Newest products', market:'China'},
  {id:'newest-shoes-cn', query:'List the newest running shoes released in China in the past 14 days.', market:'China', category:'footwear', width:390},
  {id:'newest-appliances-cn', query:'List the newest home appliances released in China in the past 14 days.', market:'China', category:'appliances'},
  {id:'newest-us', quick:'Newest products', market:'USA', direction:'USA → China', width:390},
  {id:'photo', photo:'https://cdn-shop.adafruit.com/970x728/4313-07.jpg'},
  {id:'ali-tool', query:'FNIRSI HS-02A kit', ali:true},
  {id:'ali-fallback', query:'FNIRSI HS-02A kit to Portland 97201', ali:true, fallback:true, width:390},
  {id:'ali-first', query:'Check AliExpress first for FNIRSI HS-02A kit shipped to Portland, OR 97201, then check other free sellers.', ali:true, fallback:true},
  {id:'ali-item', query:'https://www.aliexpress.com/item/1005009682292746.html', ali:true, aliOnly:true},
  {id:'ali-only', query:'Check AliExpress only for FNIRSI HS-02A kit to Portland 97201', ali:true, aliOnly:true, width:390},
  {id:'ali-tent', query:'Naturehike Cloud Up 2 20D tent', ali:true},
  {id:'ali-audio', query:'Moondrop Chu II', ali:true},
  {id:'ali-camera', query:'TTArtisan 25mm F2 Fuji X', ali:true},
  {id:'ali-decor', query:'MoveArtly Wavecrest wooden whale automaton', ali:true, fallback:'9spaceX'},
  {id:'ali-photo', photo:'https://cdn-shop.adafruit.com/970x728/4313-07.jpg', ali:true, width:390},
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
    assert.doesNotMatch([row.variant,row.recordLocator,row.recordUrl,row.productName].join(' '),
      /\benamel[- ]pin\b|\bwingleader[- ]pin\b|fourth-wing[^\s/]*[-_]pin\b|\b3[- ]book[- ]hardcover[- ]set\b|iron flame and onyx storm/i,
      'An accessory or multi-book set entered the single-novel report')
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
  const selectedSale = view.getByRole('table',{name:'Product data'}).getByRole('row',{name:/Completed sale price/i})
  await expect(selectedSale.locator('.product-data-value-line strong:visible')).toHaveText(selected.value)
  const count = commercial.find(row=>row.priceRole==='documented-completed-sales' && row.variant===selected.variant &&
    row.condition===selected.condition && row.calculationInputs.some(proof=>proof.transactionId===selected.transactionId))
  assert.ok(count, 'A public completed sale must contribute to a dated count for its edition')
  await expect(view.getByRole('table',{name:'Product data'}).getByRole('row',{name:/^Documented sales/})
    .getByText(count.value,{exact:true}).filter({visible:true})).toBeVisible()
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
  const completedRow = view.getByRole('table',{name:'Product data'}).getByRole('row',{name:/Completed sale price/i})
  await expect(completedRow.locator('.product-data-value-line strong:visible')).toHaveCount(1)
  await expect(completedRow.locator('.product-data-value-line strong:visible')).toHaveText(sale.value)
  if(figures.filter(r=>r.priceRole==='marketplace-completed-sale' && r.variant===sale.variant).length>1) {
    const other = completedRow.getByText(/^Other records \(\d+\)$/)
    await expect(other).toBeVisible()
    await other.click()
    await expect(completedRow.locator('.product-data-value-line strong:visible')).not.toHaveCount(1)
  }
  const balance=Math.round(100*(seed.sellingPrice+seed.buyerShipping-seed.totalSellingFee-seed.sellerShipping))/100
  const table=view.getByRole('table',{name:'Product data'})
  const count=figures.find(row=>row.priceRole==='documented-completed-sales' && row.variant===sale.variant && row.condition===sale.condition)
  assert.ok(count?.periodStart && count.periodEnd && count.calculationInputs.some(proof=>proof.soldAt===sale.soldAt))
  await expect(table.getByRole('row',{name:/^Documented sales/}).getByText(count.value,{exact:true})).toBeVisible()
  const projectedFee=figures.find(row=>row.priceRole==='benchmark-marketplace-fee' && row.marketplace===sale.marketplace)
  await expect(table.getByRole('row',{name:/Selling fees/}).getByText(projectedFee.value,{exact:true}).first()).toBeVisible()
  const landed=seed.landedTotal
  if (landed == null) {
    assert.ok(figures.some(r=>r.priceRole==='alternate-marketplace-net-proceeds' && Number(r.amount)===balance))
    assert.ok(result.sourceChecks.some(r=>/eBay Browse/i.test(r.title) && r.reason && r.checkedAt))
  } else {
    assert.ok(figures.some(r=>r.priceRole==='merchant-delivered-landed-cost' && r.postalCode==='97201'
      && r.shipsFromCountry==='CN' && Number(r.amount)===landed && r.calculationInputs?.length))
    const net=figures.find(r=>r.priceRole==='benchmark-one-unit-net' && r.marketplace==='mana-pool-us')
    assert.equal(Number(net?.amount),Math.round(100*(balance-landed))/100)
  }
  await view.getByRole('button',{name:'Send figures to calculator'}).click()
  for(const [name,field] of [['Resale price per unit ($)','sellingPrice'],['Shipping collected from buyer per sale ($)','buyerShipping'],
    ['Total marketplace fee per sale ($)','totalSellingFee'],['Seller-paid shipping per sale ($)','sellerShipping']]) {
    await expect(lane.getByLabel(name,{exact:true})).toHaveValue(String(seed[field]))
  }
  const results=lane.getByRole('region',{name:'Calculation results'})
  await expect(results).toContainText(money(balance)+' per unit')
  if (landed != null) {
    await expect(lane.getByLabel('Duty-paid delivered order total ($)',{exact:true})).toHaveValue(String(landed))
  } else {
    await lane.getByLabel('Acquisition basis',{exact:true}).selectOption('total')
    await expect(lane.getByLabel('Duty-paid delivered order total ($)',{exact:true})).toHaveValue('')
  }
  const profitRow=results.locator('dl > div').filter({hasText:'Net profit on order'})
  await expect(profitRow.locator('dd')).toHaveText('—')
  return {landedUSD:landed??null,proceedsBeforeAcquisitionUSD:balance,modeledProfitUSD:landed==null?null:Math.round(100*(balance-landed))/100}
}
async function checkLink(result,figures,view) {
  assert.match(result.title,/\bTFT\b|ST7789/i,'A linked product must be identified by model')
  assert.doesNotMatch(result.title,/^www\.|^https?:|OLED/i)
  const ask=figures.find(r=>r.priceRole==='merchant-retail-ask' && r.currency==='USD' && Number(r.amount)>0
    && new URL(r.recordUrl).hostname.endsWith('adafruit.com') && new URL(r.recordUrl).pathname==='/product/4313'
    && /TFT|ST7789/i.test(r.variant))
  assert.ok(ask,'Expected a one-unit offer from the requested product page')
  await expect(view.getByRole('heading',{name:result.title,exact:true})).toBeVisible()
  const listingPrice = view.getByRole('table',{name:'Product data'}).getByRole('row',{name:/Destination retail asking price/i})
  await expect(listingPrice.locator('.product-data-value-line strong:visible')).toHaveText(ask.value)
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
const launchMarketplaceNames=['JD','Taobao','Tmall']
function launchMarketplaceHost(host) {
  const domains={JD:'jd.com',Taobao:'taobao.com',Tmall:'tmall.com'}
  return launchMarketplaceNames.find(name=>host===domains[name] || host.endsWith('.'+domains[name]))
}
function exactLaunchListing(url,marketplace) {
  if(url.protocol!=='https:' || url.username || url.password || url.port) return false
  if(marketplace==='JD') return (url.hostname==='item.jd.com' && /^\/\d+\.html$/.test(url.pathname))
    || (url.hostname==='item.m.jd.com' && /^\/product\/\d+\.html$/.test(url.pathname))
  const host=marketplace==='Taobao' ? 'item.taobao.com' : 'detail.tmall.com'
  const ids=url.searchParams.getAll('id')
  return url.hostname===host && url.pathname==='/item.htm' && ids.length===1 && /^\d+$/.test(ids[0])
}
async function checkNewest(result,view,market,category) {
  const scope=result.report.launchResearch
  assert.ok(scope?.listRequested,'A list request should return a launch report')
  assert.equal(scope.targetMarket,market)
  if(category) assert.ok(scope.categories.includes(category),'The launch search must use the requested category')
  const timeZone=market==='China' ? 'Asia/Shanghai' : 'America/New_York'
  const marketDate = new Intl.DateTimeFormat('sv-SE',{timeZone,year:'numeric',month:'2-digit',day:'2-digit'})
    .format(new Date(result.checkedAt))
  assert.equal(scope.to,marketDate)
  assert.equal((Date.parse(scope.to)-Date.parse(scope.from))/86400000,13,'The window includes 14 calendar dates')
  const demand=result.sections.find(section=>section.title==='Product and demand')
  assert.ok(scope.records.every(record=>record.releaseDate>=scope.from && record.releaseDate<=scope.to && record.country===market))
  for(const record of scope.records.slice(0,6)) {
    assert.ok(demand.paragraphs.some(paragraph=>paragraph.citations.some(c=>c.url===record.recordUrl && c.date===record.releaseDate)),
      'Show the official release link and the actual release date')
  }
  await expect(view).toContainText(`from ${scope.from} through ${scope.to}`)
  if(!scope.records.length) await expect(view).toContainText('No dated exact-model launch qualified')
  const marketplaceAttempts=scope.marketplaceAttempts||[]
  if(market==='China') {
    const searched=marketplaceAttempts.filter(r=>launchMarketplaceNames.includes(r.publisher))
    assert.deepEqual([...new Set(searched.map(r=>r.publisher))].sort(),launchMarketplaceNames,
      'The China check must account for JD, Taobao, and Tmall, including blocked pages')
    for(const attempt of searched) {
      assert.ok(attempt.status && attempt.reason && Number.isFinite(Date.parse(attempt.checkedAt)),
        'Each provider outcome needs a reason and a check time')
      const url=new URL(attempt.url)
      assert.equal(url.protocol,'https:')
      assert.equal(launchMarketplaceHost(url.hostname),attempt.publisher)
    }
    for(const row of scope.records) {
      const brand=new URL(row.recordUrl)
      assert.equal(brand.protocol,'https:')
      assert.ok(!launchMarketplaceHost(brand.hostname) && row.recordLocator && row.excerpt,
        'A brand-owned record must establish the launch date')
      for(const match of row.marketplaceMatches||[]) {
        assert.ok(launchMarketplaceNames.includes(match.marketplace) && exactLaunchListing(new URL(match.recordUrl),match.marketplace),
          'A marketplace link must identify the exact listing')
        assert.ok(match.title && Number.isFinite(Date.parse(match.checkedAt)))
      }
      for(const match of row.marketplaceCatalogMatches||[]) {
        const source=new URL(match.recordUrl)
        assert.equal(launchMarketplaceHost(source.hostname),match.marketplace)
        assert.ok(!exactLaunchListing(source,match.marketplace) && exactLaunchListing(new URL(match.itemUrl),match.marketplace))
        assert.ok(match.title && match.recordLocator && Number.isFinite(Date.parse(match.checkedAt)))
      }
    }
    assert.ok(scope.records.length,'A live China launch search should return dated brand evidence')
    if(category) assert.ok(scope.records.every(row=>row.category===category),'Respect the requested category throughout')
    else assert.ok(new Set(scope.records.map(row=>row.category)).size>1,'Return more than one product category')
    await expect(view.getByRole('table',{name:'New products in China'})).toBeVisible()
  }
  return {market,from:scope.from,to:scope.to,records:scope.records.length,
    marketplaceAttempts,categories:[...new Set(scope.records.map(row=>row.category).filter(Boolean))],
    listings:scope.records.flatMap(row=>row.marketplaceMatches||[]),catalogs:scope.records.flatMap(row=>row.marketplaceCatalogMatches||[])}
}
async function checkAliExpress(result,view,figures,photo) {
  const source=result.report.productEvidence?.aliexpress
  assert.ok(source && source.marketplace==='AliExpress')
  assert.ok(['www.aliexpress.us','www.aliexpress.com'].includes(new URL(source.searchUrl).hostname))
  if(!source.storefrontOnly) assert.ok(source.attempts.some(row=>row.status==='permission required'))
  const region=view.getByRole('region',{name:'AliExpress sourcing'})
  await expect(region.getByRole('heading',{name:source.storefrontOnly?'AliExpress only':'AliExpress first'})).toBeVisible()
  const direct=source.directChecks || []
  if(direct.length) {
    const audit=region.getByText(/^Direct AliExpress source checks/)
    await expect(audit).toBeVisible()
    await audit.click()
    for(const check of direct) {
      assert.ok(['www.aliexpress.com','www.aliexpress.us'].includes(new URL(check.url).hostname))
      assert.ok(check.checkedAt)
    }
  }
  if(/^AliExpress item /.test(result.title)) {
    const policy=direct.find(row=>row.url.endsWith('/robots.txt'))
    assert.ok(policy,'A direct URL must record the publisher policy check')
    const item=direct.find(row=>row.url===source.candidates[0].recordUrl)
    assert.ok(item?.status || ['unavailable','rate limited'].includes(policy.status),
      'The report must show the direct item result or the publisher policy check that prevented it')
  }
  const comparison=result.report.sourcingComparison
  if(comparison) {
    const table=view.getByRole('table',{name:'Product data'})
    assert.equal(comparison.checkout,undefined,'Name-only lookup cannot create a checkout record')
    for(const offer of comparison.offers) {
      const matching=figures.find(row=>row.priceRole==='merchant-delivered-landed-cost' && row.recordUrl===offer.recordUrl && row.variant===offer.variant)
      assert.ok(matching,'The delivered seller total must come from the underlying exact offer')
      assert.equal(offer.value,matching.value)
      const landed=table.getByRole('row',{name:/Full landed cost/})
      await expect(landed.getByText(offer.value,{exact:true}).first()).toBeVisible()
      assert.ok(offer.components.every(item=>item.status==='sourced' && item.recordLocator))
    }
  }
  if(result.title==='FNIRSI HS-02A kit' && !source.storefrontOnly) {
    assert.equal(comparison.destination,'Portland, OR 97201')
    assert.equal(comparison.quantity,1)
    assert.ok(comparison.offers.some(offer=>offer.seller==='OpenELAB' && /C2C Cable & Storage Bag/i.test(offer.variant)),
      'The OpenELAB comparison must identify the package actually priced')
  }
  await expect(region.getByRole('link',{name:'Search on AliExpress'})).toHaveAttribute('href',source.searchUrl)
  if(source.storefrontOnly) {
    assert.equal(result.sourceScope,'aliexpress-only')
    assert.ok(!result.calculatorInputs)
    assert.ok(!result.report.competitorAnalysis)
    for(const url of [...source.attempts.map(row=>row.url), ...source.candidates.map(row=>row.recordUrl)]) {
      assert.ok(['www.aliexpress.us','www.aliexpress.com'].includes(new URL(url).hostname))
    }
    await expect(view.getByRole('region',{name:'Competitor analysis'})).toHaveCount(0)
    if(result.query.includes('Portland 97201')) {
      assert.equal(result.title,'FNIRSI HS-02A kit')
      assert.equal(result.report.investmentContext.deliveryDestination,'Portland, OR 97201')
      assert.ok(!source.searchUrl.includes('97201'))
      await expect(region.getByText('Ship to Portland, OR 97201')).toBeVisible()
      await expect(region.getByText(/checkout price, shipping and taxes remain unverified/)).toBeVisible()
      const productData=region.getByRole('table',{name:'Product data'})
      for(const label of ['Item price','Shipping','Tax','Import duty','Other checkout fees','Checkout total']) {
        await expect(productData.getByRole('rowheader',{name:label,exact:true})).toBeVisible()
      }
    }
  } else await expect(view.getByRole('region',{name:'Competitor analysis'})).toBeVisible()
  if(photo) await expect(region).toContainText('Search based on visible product details')
  if(source.candidates.length && !source.storefrontOnly) await region.getByText(/^AliExpress listing leads/).click()
  for(const lead of source.candidates) {
    assert.equal(lead.status,'unverified')
    assert.match(lead.listingId,/^\d+$/)
    assert.ok(!figures.some(row=>row.recordUrl===lead.recordUrl),'Index leads cannot supply prices or checkout figures')
    await expect(region.getByRole('link',{name:new RegExp(lead.listingId)})).toBeVisible()
  }
  const prices=(result.report.productEvidence?.observations || []).filter(row=>row.sourcingMethod==='shop-catalog')
  for(const row of prices) {
    const listing = new URL(row.recordUrl)
    const original = new URL(row.calculationInputs[0].recordUrl)
    assert.equal(row.priceRole,'merchant-retail-ask')
    assert.equal(row.useForCost,false)
    assert.equal(row.shipsFromCountry,undefined)
    assert.equal(listing.searchParams.get('variant'),row.variantId)
    assert.equal(original.origin,listing.origin)
    assert.equal(original.pathname,listing.pathname+'.js')
  }
  const catalogPrices = figures.filter(row=>row.priceRole==='shop-catalog-price-reference')
  for (const row of [...prices,...catalogPrices]) {
    const listed = view.getByRole('table',{name:'Product data'}).locator('.product-data-figure')
      .filter({hasText:row.seller}).filter({hasText:row.variant})
    await expect(listed.getByText(row.value,{exact:true}).filter({visible:true}).first()).toBeVisible()
  }
  return {checkedAt:source.checkedAt,candidates:source.candidates,attempts:source.attempts,direct,searchUrl:source.searchUrl,prices,comparison,
    fallbackSellers:result.report.competitorAnalysis?.sellerCount}
}

async function checkAliFallback(result, view, seller) {
  const comparison = result.report.sourcingComparison
  assert.equal(comparison.destination, 'Portland, OR 97201')
  const offer = comparison.offers.find(row => row.seller === seller)
  assert.ok(offer?.conditional && offer.components.length >= 4)
  const charges = view.getByRole('table', {name:'Product data'})
  for (const [label,pattern] of [['Supplier item price',/item price|warehouse price|product price/i],
    ['Import freight',/shipping|international delivery/i],['Purchase sales tax',/Oregon general purchase sales tax/i],
    ['Import duty and tax',/import dut(?:y|ies)/i]]) {
    const component = offer.components.find(row => pattern.test(row.label))
    assert.ok(component, label)
    const row = charges.getByRole('row',{name:new RegExp('^'+label+'\\b')})
    const figure = row.locator('.product-data-figure:visible').filter({hasText:component.label}).first()
    await expect(figure.getByText(component.value,{exact:true})).toBeVisible()
    await figure.locator('summary').first().click()
    await expect(figure.locator('a').first()).toHaveAttribute('href',component.recordUrl)
    await figure.locator('summary').first().click()
  }
  await expect(charges.getByRole('row',{name:/Full landed cost/}).getByText(offer.value,{exact:true}).first()).toBeVisible()
}

async function checkFnirsiResale(result, figures, view) {
  const table=view.getByRole('table',{name:'Product data'})
  const sale=figures.find(row=>row.priceRole==='marketplace-comparable-sale' && /six tips and stand/i.test(row.variant))
  const count=figures.find(row=>row.priceRole==='marketplace-comparable-listing-sold')
  assert.ok(sale && count && !count.observationDate && !count.periodEnd)
  for (const [heading,entry] of [[/Completed sale price/,sale],[/Sold count|Documented sales/,count]]) {
    const row=table.getByRole('row',{name:heading})
    const figure=row.locator('.product-data-figure:visible').filter({hasText:entry.value}).first()
    await expect(figure).toBeVisible()
    await figure.locator('summary').first().click()
    await expect(figure.locator('a').first()).toHaveAttribute('href',entry.recordUrl)
    await figure.locator('summary').first().click()
  }
  assert.equal(figures.some(row=>row.priceRole==='completed-resale-projected-net' && row.transactionId===sale.transactionId),false)
  const floor=figures.find(row=>row.priceRole==='benchmark-resale-floor-after-fees' && row.postageZone===1)
  const fee=figures.find(row=>row.priceRole==='benchmark-marketplace-fee' && row.acquisitionRecordUrl===floor?.recordUrl && row.postageZone===1)
  const projected=figures.find(row=>row.priceRole==='benchmark-price-parity-net' && row.acquisitionRecordUrl===floor?.recordUrl)
  assert.ok(floor && fee && projected, 'The one-tip kit needs the published fee/postage scenario and break-even without a matched transaction')
  await expect(table.getByRole('row',{name:/Break-even selling price/}).getByText(floor.value,{exact:true}).first()).toBeVisible()
  await expect(table.getByRole('row',{name:/Selling fees/}).getByText(fee.value,{exact:true}).first()).toBeVisible()
  await expect(table.getByRole('row',{name:/Projected net profit/}).getByText(projected.value,{exact:true})).toBeVisible()
  return {comparableSale:sale.value,listingBadge:count.value,modeledFee:fee.value,modeledNet:projected.value,breakEven:floor.value}
}

async function check(test) {
  const context = await browser.newContext({viewport:{width:test.width || (test.id==='photo'?390:1366),height:900}, reducedMotion:'reduce'})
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
    } else if(test.quick) await lane.getByRole('button',{name:test.quick,exact:true}).click()
    else await lane.getByLabel('Product or question',{exact:true}).fill(test.query)
    async function submit(priorId) {
      const received = page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/tradelane/research')
      await lane.getByRole('button',{name:'Analyze',exact:true}).click()
      const posted = await received
      assert.equal(posted.status(),202)
      assert.equal(posted.request().postDataJSON().allowExternalAi,false)
      if(priorId) assert.equal(posted.request().postDataJSON().previousJobId,priorId)
      const job = await posted.json()
      let state
      await expect.poll(async()=>{
        state = await (await context.request.get(origin+'/api/jobs/'+job.id)).json()
        return state.status
      },{timeout:220000,intervals:[1500,3200,5000]}).toMatch(/^(done|error)$/)
      assert.equal(state.status,'done',state.error)
      return {job,result:state.result}
    }
    let {job,result} = await submit()
    const view=lane.getByRole('article',{name:'Product analysis'}).last()
    if(test.id==='card') {
      await expect(view).toBeVisible()
      await lane.getByLabel('Follow-up question',{exact:true}).fill("Find the actual duty-paid cost to ship that exact Nykthos card from China to Portland so I can see the net profit on the $36 sale.")
      const initialTitle=result.title
      ;({result}=await submit(job.id))
      assert.equal(result.title,initialTitle,'The follow-up must preserve the exact printing and condition')
      assert.match(result.report.investmentContext.deliveryDestination,/^Portland, OR 97201$/i)
    }
    await expect(view).toBeVisible()
    assert.deepEqual(result.sections.map(s=>s.title),test.aliOnly?[]:headings)
    assert.equal(result.modelProvider,'free-sources')
    assert.ok(result.title && result.checkedAt)
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth+1),'Viewport overflows')
    assert.deepEqual(errors,[])
    if(test.id==='tool') await expect(view.getByRole('table',{name:'Product data'})).toBeVisible()
    if(['tool','kitchen','card','book','repair'].includes(test.id)) {
      const notes = view.getByText('Analysis notes and sources',{exact:true})
      await expect(notes).toBeVisible()
      assert.equal(await notes.evaluate(summary=>summary.parentElement.open),false)
      const competitors = view.getByRole('region',{name:'Competitor analysis'})
      await expect(competitors).toBeVisible()
      if(result.report.competitorAnalysis?.sellerCount) {
        const table = competitors.getByRole('table',{name:'Competitor offers'})
        await expect(table).toBeVisible()
        await expect(table.getByRole('columnheader',{name:'Shipping & tax'})).toBeVisible()
        const ranked = result.report.competitorAnalysis.currencyGroups.filter(group=>group.deliveredSellerCount>=2)
        if(ranked.length) await expect(table.getByText('Lowest delivered price').first()).toBeVisible()
      }
    }
    const figures=result.report.sections.flatMap(section=>(section.items||[])).filter(x=>x.value && x.recordUrl)
    const metrics=figures.filter(x=>x.priceRole || x.unit==='chart rank' || x.releaseDate)
      .map(x=>({label:x.label,value:x.value,role:x.priceRole,url:x.recordUrl,date:x.releaseDate||x.observationDate||x.periodEnd||x.checkedAt,
        category:x.category,launchBasis:x.launchBasis}))
    const output={id:test.id,title:result.title,checkedAt:result.checkedAt,recommendation:result.recommendation,
      metrics,sections:result.sections,checks:result.sourceChecks,seed:result.calculatorInputs}
    if(test.id==='ali-fallback' || test.id==='tool') {
      await writeFile('test-results/tradelane-live-'+test.id+'.json',JSON.stringify(output,null,2))
      await view.getByRole('table',{name:'Product data'}).screenshot({path:'test-results/tradelane-live-'+test.id+'-table.png'})
    }
    if(test.market) output.launchWindow=await checkNewest(result,view,test.market,test.category)
    if(test.ali) output.aliexpress=await checkAliExpress(result,view,figures,test.photo)
    if(test.fallback) await checkAliFallback(result,view,test.fallback===true ? 'OpenELAB' : test.fallback)
    if(test.id==='ali-fallback' || test.id==='tool') output.resaleTable=await checkFnirsiResale(result,figures,view)
    if(test.id==='ali-tent') {
      const retail=figures.find(row=>row.priceRole==='merchant-checkout-delivered-price' && row.seller==='Wild Trail')
      assert.ok(retail?.value, 'The same-product domestic checkout total should be refreshed')
      const table=view.getByRole('table',{name:'Product data'})
      await expect(table.getByRole('row',{name:/Destination retail total/}).getByText(retail.value,{exact:true}).first()).toBeVisible()
      const shipping=retail.calculationInputs.find(row=>/shipping to Portland/i.test(row.label))
      await expect(table.getByRole('row',{name:/Destination buyer shipping/}).getByText(shipping.value,{exact:true}).first()).toBeVisible()
      await expect(table.getByRole('row',{name:/Full landed cost/})).not.toContainText(retail.value)
    }
    if(test.id==='ali-only') {
      const testCapture = [
        'AliExpress checkout', 'Item URL: https://www.aliexpress.com/item/1005006735806317.html',
        'Seller: Test checkout fixture', 'Variant: FNIRSI HS-02A kit', `Capture date: ${new Date(Date.now()-60000).toISOString()}`,
        'Condition: New', 'Pack quantity: 1', 'Quantity: 1', 'Currency: USD', 'Destination: US 97201',
        'Item subtotal: 20', 'Shipping: 4', 'Tax: 2', 'Duties: Included in item price', 'Other fees: 0', 'Checkout total: 26',
      ].join('\n')
      await view.getByRole('button',{name:'Add AliExpress checkout evidence'}).click()
      await lane.getByLabel('Page text',{exact:true}).fill(testCapture)
      const imported=await submit(job.id)
      assert.equal(imported.result.sourceScope,'aliexpress-only')
      const saved=imported.result.report.aliexpressCapture
      assert.equal(saved.orderTotal,'26.00',JSON.stringify(saved.issues))
      const productData=view.getByRole('table',{name:'Product data'})
      for(const [label,value] of [['Item price','USD 20.00'],['Shipping','USD 4.00'],['Tax','USD 2.00'],['Import duty','Included in item price'],['Other checkout fees','USD 0.00'],['Checkout total','USD 26.00']]) {
        const row=productData.getByRole('row',{name:new RegExp(`^${label} `)})
        await expect(row.getByText(value,{exact:true})).toBeVisible()
        await expect(row.getByText('User-provided',{exact:true})).toBeVisible()
        const evidence = row.locator('summary').filter({hasText:'View evidence'})
        await expect(evidence).toBeVisible()
        await evidence.click()
        await expect(row.locator('a[href="https://www.aliexpress.com/item/1005006735806317.html"]')).toBeVisible()
      }
      await lane.getByLabel('Follow-up question',{exact:true}).fill('Recheck AliExpress')
      const rechecked=await submit(imported.job.id)
      assert.deepEqual(rechecked.result.report.aliexpressCapture,saved)
      output.checkoutFixture = {complete:saved.complete,sameCaptureRetained:true,fields:saved.records.map(row=>row.priceRole)}
    }
    if(test.id==='ali-tool') {
      await lane.getByLabel('Follow-up question',{exact:true}).fill('Recheck AliExpress')
      const {result:recheck}=await submit(job.id)
      assert.equal(recheck.title,result.title)
      assert.notEqual(recheck.sourceScope,'aliexpress-only')
      const checkedAgain = recheck.report.sections.flatMap(section=>section.items || [])
      output.aliexpressRecheck=await checkAliExpress(recheck,view,checkedAgain,false)
    }
    await writeFile('test-results/tradelane-live-'+test.id+'.json',JSON.stringify(output,null,2))
    if(test.id==='card') {
      output.calculatorTest=await checkCard(result,figures,view,lane,context)
      await writeFile('test-results/tradelane-live-card.json',JSON.stringify(output,null,2))
    }
    if(test.id==='book') await checkBook(result,figures,view,context)
    if(test.id==='makeup-wipes') {
      const chinaPrice = figures.find(row=>row.priceRole==='china-wholesale-listing' && row.country==='CN')
      assert.ok(chinaPrice?.packQuantity===25 && chinaPrice.minOrderQuantity>0 && chinaPrice.currency==='CNY',
        'The report needs a live China listing with an explicit pack and minimum order')
      assert.equal(chinaPrice.useForCost,false)
      assert.ok(!result.calculatorInputs?.landedTotal && !figures.some(row=>row.priceRole==='merchant-delivered-landed-cost'))
      assert.ok(!figures.some(row=>['benchmark-landed-cost-ceiling','market-break-even','published-freight-shortfall'].includes(row.priceRole)),
        'A destination retailer’s different product must not supply the China pack’s break-even figures')
      const table = view.getByRole('table',{name:'Product data'})
      const supplier = table.getByRole('row',{name:/Supplier item price/})
      await expect(supplier.getByText(chinaPrice.value,{exact:true})).toBeVisible()
      await expect(supplier).not.toContainText(/Grove|iKate/i)
      await expect(view.getByRole('link',{name:'Search Made-in-China suppliers'})).toBeVisible()
      await supplier.locator('summary').first().click()
      await expect(supplier.locator('a').first()).toHaveAttribute('href',chinaPrice.recordUrl)
      await supplier.locator('summary').first().click()
      await table.screenshot({path:'test-results/tradelane-live-makeup-wipes-table.png'})
    }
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
      await expect(view.getByRole('table',{name:'Product data'})).toContainText('USD 21.00')
      assert.equal(seed.landedTotal,undefined,'Unknown additional import charges must stay outside a full landed total')
    }
    assert.deepEqual(errors,[])
    if(test.id==='tool'||test.id==='photo') await page.screenshot({path:'test-results/tradelane-live-'+test.id+'.png'})
    if(test.id==='ali-fallback') await view.getByRole('table',{name:'Product data'}).screenshot({path:'test-results/tradelane-live-product-data.png'})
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
