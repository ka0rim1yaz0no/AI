import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { chromium, expect } from '@playwright/test'

const site = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud'
const localChrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const executablePath = process.env.AISSISTLY_CHROME || (existsSync(localChrome) ? localChrome : undefined)
const browser = await chromium.launch({ executablePath, headless: true })
const cases = [
  { name: 'OXO Good Grips Swivel Peeler', reverse: true },
  { name: 'OXO Good Grips Swivel Peeler', reverse: false },
  { name: 'Pololu 2133', reverse: true },
  { name: 'Smirnoff Vodka 750 mL', reverse: false },
  { name: 'Allagash White 6-Pack', reverse: false },
]

async function check({ name, reverse }) {
  const context = await browser.newContext({ reducedMotion: 'reduce' })
  let chatId
  try {
    const page = await context.newPage()
    const failures = []
    page.on('pageerror', error => failures.push(error.message))
    await page.goto(site)
    const status = await (await context.request.get(site + '/api/status')).json()
    assert.equal(status.costPolicy, 'local-only')
    assert.equal(status.externalAIAvailable, false)
    if (reverse) await page.getByRole('button', { name: /USA\s*→\s*China/ }).click()
    await page.getByLabel('Product or question').fill(name)
    const [reply] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/research' && r.request().method() === 'POST'),
      page.getByRole('button', { name: 'Analyze product' }).click(),
    ])
    assert.equal(reply.status(), 202)
    const job = await reply.json()
    chatId = job.chatId
    const table = page.getByRole('table', { name: 'Product data' })
    await expect(table).toBeVisible({ timeout: 130000 })
    await expect(table.getByRole('row', { name: /^Order quantity/ })).toContainText('1 unit')
    const model = (await (await context.request.get(site + '/api/jobs/' + job.id)).json()).result
    assert.equal(model.marketplaceResearch.product, name)
    assert.equal(model.direction, reverse ? 'US_CN' : 'CN_US')
    const figures = (model.sections || []).flatMap(section => section.items || [])
    const postage = figures.find(row => row.label === 'USPS published small-parcel postage benchmark')
    const delivery = figures.find(row => row.priceRole === 'exact-international-freight')
    const carrier = figures.find(row => row.shippingRole === 'carrier-base-tariff')
    const subtotal = figures.find(row => row.priceRole === 'published-cost-subtotal')
    if (reverse) {
      assert.ok(delivery?.recordUrl || postage?.recordUrl?.startsWith('https://pe.usps.com/') || carrier?.recordUrl)
      await expect(table.getByRole('row', { name: /^Import freight/ })).toContainText((delivery || postage || carrier).value)
    }
    if (name === 'OXO Good Grips Swivel Peeler') {
      const offer = figures.find(row => row.sourceName === 'Hardware Supply' && /retail asking price/i.test(row.label))
      assert.match(offer?.recordUrl || '', /^https:\/\/www\.myhardwaresupply\.com\//)
      await expect(table.getByRole('row', { name: /^Manufacturing origin/ })).toContainText('China')
      await expect(table.getByRole('row', { name: /^Seller’s order minimum/ })).toContainText('USD')
      await expect(table.getByText(offer.value, { exact: true }).first()).toBeVisible()
      assert.equal(figures.some(row => row.priceRole === 'china-us-origin-surcharge-scenario'), false)
      await expect(table.getByRole('row', { name: /^Other international sellers/ })).toBeVisible()
      if (!reverse && !delivery) {
        const completePrimary = figures.some(row => row.shippingRole === 'carrier-shipping-benchmark' && /SF /.test(row.label))
        if (!completePrimary) {
          const dhlBase=figures.find(row => row.shippingRole === 'carrier-base-tariff' && /DHL/.test(row.label))
          assert.match(dhlBase?.recordUrl || '', /^https:\/\/mydhlplus\.dhl\.com\//)
          await expect(table.getByRole('row', { name: /^Import freight/ })).toContainText(dhlBase.value)
        }
        await expect(table.getByRole('row', { name: /^Projected profit/ })).toContainText('Published freight alone exceeds the resale price')
      }
      if (!reverse) {
        const tariff = figures.find(row => row.priceRole === 'us-base-duty-reference')
        assert.match(tariff?.recordUrl || '', /^https:\/\/hts\.usitc\.gov\//)
        await expect(table.getByRole('row', { name: /^Import duty and tax/ })).toContainText(tariff.value)
      }
    }
    if (name === 'Allagash White 6-Pack' || name === 'Smirnoff Vodka 750 mL') {
      assert.equal(figures.some(row => /carrier-|USPS published small-parcel/.test(row.shippingRole || row.label)), false)
    }
    if (name === 'Pololu 2133') {
      assert.ok(subtotal?.calculationInputs.length >= 2)
      const landed = table.getByRole('row', { name: /^Landed cost/ })
      await expect(landed).toContainText(subtotal.value)
      await expect(landed).toContainText('Conditional calculation')
      await landed.getByText('View evidence', { exact: true }).click()
      await expect(landed).toContainText('Published records below')
      await expect(table.getByRole('row', { name: /^Projected profit/ })).toContainText('Resale needed to cover these costs')
    }
    assert.deepEqual(failures, [])
    console.log(JSON.stringify({ name, direction: model.direction,
      table: (await table.innerText()).split('\n').filter(Boolean),
      fiscalSources: figures.filter(row => /postage benchmark|VAT|excise|subtotal|retail asking price|DHL|KitchenTime|Meesterslijpers|freight alone|base duty rate|Section 301/i.test(row.label))
        .map(row => ({ label: row.label, value: row.value, source: row.recordUrl, locator: row.recordLocator })),
      fallbacks: model.productEvidence?.attempts?.map(row => [row.sourceName, row.status]) }))
  } finally {
    if (chatId) assert.equal((await context.request.delete(site + '/api/chats/' + chatId)).status(), 200)
    await context.close()
  }
}

try {
  const results = await Promise.allSettled(cases.map(check))
  for (const result of results) if (result.status === 'rejected') console.error(result.reason)
  assert.ok(results.every(result => result.status === 'fulfilled'), 'Every public product-name check must pass')
} finally {
  await browser.close()
}
