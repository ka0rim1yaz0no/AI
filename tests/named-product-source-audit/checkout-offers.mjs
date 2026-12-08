import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { chromium, expect } from '@playwright/test'

const site = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud'
const localChrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const executablePath = process.env.AISSISTLY_CHROME || (existsSync(localChrome) ? localChrome : undefined)
const browser = await chromium.launch({ executablePath, headless: true })
const scope = /(?:delivery|import|tax|freight|landed|resale|published product price|auction hammer|selling fee|eBay US|Iowa)/i
const cases = [
  { name: 'MoveArtly Wavecrest wooden whale automaton', direction: 'CN_US', seller: '9spaceX', feeReference: true },
  { name: 'OSH Park ColecoVision Composite Video Board v1.3', direction: 'US_CN', seller: 'OSH Park' },
  { name: 'Creality Ender-3 V2', direction: 'CN_US', auction: true, feeReference: true },
  { name: 'eMoMo RemoP40LA', direction: 'CN_US', seller: 'Life Easy Supply', feeReference: true },
  { name: "Tito's Handmade Vodka 750 mL", direction: 'CN_US', wholesale: true },
  { name: 'Pololu 2510', direction: 'US_CN' },
  { name: 'Breville Bambino Plus', direction: 'US_CN' },
]

async function check({ name, direction, seller, auction, feeReference, wholesale }) {
  const context = await browser.newContext({ reducedMotion: 'reduce' })
  let chatId
  try {
    const page = await context.newPage()
    const errors = []
    page.on('pageerror', error => errors.push(error.message))
    await page.goto(site)
    if (direction === 'US_CN') await page.getByRole('button', { name: /USA\s*→\s*China/ }).click()
    await page.getByLabel('Product or question').fill(name)
    const [reply] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/research' && r.request().method() === 'POST'),
      page.getByRole('button', { name: 'Analyze product' }).click(),
    ])
    assert.equal(reply.status(), 202)
    const job = await reply.json()
    chatId = job.chatId
    let completed
    await expect.poll(async () => {
      completed = await (await context.request.get(`${site}/api/jobs/${job.id}`)).json()
      return completed.status
    }, { timeout: 220000, intervals: [1500, 2500, 5000], message: `Research job for ${name}` }).toMatch(/^(?:done|error)$/)
    assert.equal(completed.status, 'done', completed.error)
    const table = page.getByRole('table', { name: 'Product data' })
    await expect(table).toBeVisible({ timeout: 30000 })
    await expect(table.getByRole('row', { name: /^Order quantity/ })).toContainText('1 unit')
    const { result } = completed
    assert.equal(result.direction, direction)
    assert.equal(result.marketplaceResearch.product.toLowerCase(), name.toLowerCase())
    const rows = result.sections.flatMap(section => section.items)
    if (auction) {
      const record = rows.find(row => row.priceRole === 'auction-archive-hammer')
      assert.match(record?.recordUrl || '', /^https:\/\/uxsearch\.app\/sold\//)
      assert.ok(record.listingUrl && record.observationDate && record.useForCost === false)
      const completedSales = table.getByRole('row', { name: /^Auction hammer price/ })
      await expect(completedSales).toContainText(record.value)
      await completedSales.getByText('View evidence', { exact: true }).first().click()
      await expect(completedSales.getByRole('link', { name: 'Open listing' })).toBeVisible()
      assert.ok(!rows.some(row => row.priceRole === 'completed-resale-projected-net'))
    }
    if (feeReference) {
      const record = rows.find(row => row.generalReference && row.priceRole === 'marketplace-fee-schedule')
      assert.ok(record?.useForCost === false && record.observationDate)
      await expect(table.getByRole('row', { name: /^Selling fees/ })).toContainText('Published schedule')
      await expect(table.getByRole('row', { name: /^Selling fees/ })).toContainText('The fee total still depends on the transaction')
      assert.ok(!rows.some(row => row.priceRole === 'completed-resale-projected-net'))
    }
    if (wholesale) {
      const record = rows.find(row => row.priceRole === 'iowa-wholesale-delivered-bottles')
      assert.match(record?.recordUrl || '', /^https:\/\/admin\.iowaabd\.com\/snapshot\/inventory/)
      await expect(table.getByRole('row', { name: /^Wholesale deliveries/ })).toContainText(record.value)
      assert.ok(!rows.some(row => row.priceRole === 'marketplace-fee-schedule'))
    }
    const costs = rows.filter(row => ['merchant-delivered-landed-cost', 'merchant-price-and-international-delivery'].includes(row.priceRole))
    for (const cost of costs) {
      const [product, ...shippingAndCharges] = cost.calculationInputs
      const freight = shippingAndCharges.find(row => /delivery/i.test(row.label) && /^\w{3} \d/.test(row.value))
      assert.ok(product.recordUrl && freight?.recordUrl)
      assert.equal(Math.round((Number(product.value.replace(/[^.\d]/g, '')) +
        Number(freight.value.replace(/[^.\d]/g, ''))) * 100), Math.round(Number(cost.amount) * 100))
      await expect(table.getByRole('row', { name: /^Landed cost/ })).toContainText(cost.value)
      if (cost.priceRole === 'merchant-delivered-landed-cost') {
        assert.ok(shippingAndCharges.some(row => /included|prepaid/i.test(row.value)))
        await expect(table.getByRole('row', { name: /^Import duty and tax/ })).toContainText(/included|prepaid/i)
        await expect(table.getByRole('row', { name: /^Projected profit/ })).toContainText('Resale needed to recover the delivered purchase')
      }
    }
    assert.deepEqual(errors, [])
    const status = await (await context.request.get(`${site}/api/status`)).json()
    assert.equal(status.costPolicy, 'local-only')
    assert.equal(status.externalAIAvailable, false)
    console.log(JSON.stringify({ name, direction, seller,
      table: (await table.innerText()).split('\n').filter(Boolean),
      figures: rows.filter(row => scope.test(row.label)).map(row =>
        ({ label: row.label, value: row.value, record: row.recordUrl, conditions: row.conditions })),
      sellerChecks: result.productEvidence?.attempts?.filter(row => row.sourceName === seller || row.sourceName === 'Published seller delivery'),
    }))
  } finally {
    if (chatId) {
      const deleted = await context.request.delete(`${site}/api/chats/${chatId}`)
      if (!deleted.ok()) console.error(`Could not clean up the isolated chat for ${name} (${deleted.status()})`)
    }
    await context.close()
  }
}

try {
  const outcomes = []
  for (let index = 0; index < cases.length; index += 2) {
    outcomes.push(...await Promise.allSettled(cases.slice(index, index + 2).map(check)))
  }
  for (const outcome of outcomes) if (outcome.status === 'rejected') console.error(outcome.reason)
  assert.ok(outcomes.every(outcome => outcome.status === 'fulfilled'), 'Every product-name browser check must pass')
} finally {
  await browser.close()
}
