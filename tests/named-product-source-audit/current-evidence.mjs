import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { chromium, expect } from '@playwright/test'

const site = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud'
const chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser = await chromium.launch({
  executablePath: process.env.AISSISTLY_CHROME || (existsSync(chrome) ? chrome : undefined),
  headless: true,
})

async function ask(query, verify) {
  const context = await browser.newContext({ reducedMotion: 'reduce' })
  let chatId
  try {
    const page = await context.newPage()
    await page.goto(site)
    await page.getByLabel('Product or question').fill(query)
    const [response] = await Promise.all([
      page.waitForResponse(r => new URL(r.url()).pathname === '/api/research' && r.request().method() === 'POST'),
      page.getByRole('button', { name: 'Analyze product', exact: true }).click(),
    ])
    assert.equal(response.status(), 202)
    const job = await response.json()
    chatId = job.chatId
    let state
    await expect.poll(async () => {
      state = await (await context.request.get(`${site}/api/jobs/${job.id}`)).json()
      return state.status
    }, { timeout: 180000, intervals: [1000, 2500, 4500] }).toMatch(/^(done|error)$/)
    assert.equal(state.status, 'done', state.error)
    await verify(state.result, page.getByRole('article', { name: 'Conversation turn' }).last())
  } finally {
    if (chatId) await context.request.delete(`${site}/api/chats/${chatId}`)
    await context.close()
  }
}

try {
  const checks = await Promise.allSettled([
    ask('What is the current price for Adafruit 4313 display?', async (report, turn) => {
      const price = report.productQueryScope
      assert.equal(price.metric, 'price')
      const exact = price.items.find(item=>item.recordUrl === 'https://www.adafruit.com/product/4313')
      assert.ok(exact?.observationDate && exact?.checkedAt && exact?.recordLocator && exact?.currency)
      const result = turn.getByRole('region', { name: 'Current asking prices' })
      await expect(result.getByRole('table', { name: 'Current asking prices' })).toContainText(exact.value)
      await expect(turn.getByRole('region', { name: 'Import decision' })).toHaveCount(0)
      console.log(JSON.stringify({ price: exact.value, observed: exact.observationDate, source: exact.recordUrl }))
    }),
    ask('How many units did Allagash White 6-Pack sell on eBay today?', async (report, turn) => {
      const sales = report.productQueryScope
      assert.equal(sales.metric, 'sales')
      assert.equal(sales.scope, 'USA on eBay')
      assert.deepEqual(sales.items, [])
      const result = turn.getByRole('region', { name: 'Sold count' })
      await expect(result).toContainText('did not establish a dated sales count')
      await expect(result).toContainText(sales.window)
      await expect(result.getByRole('table')).toHaveCount(0)
      console.log(JSON.stringify({ sales: sales.scope, day: sales.window, datedCounts: sales.items.length }))
    }),
    ask('What was trending on JD on 2025-01-15?', async (report, turn) => {
      assert.ok(report.trendRoundup)
      assert.deepEqual(report.trendRoundup.records, [])
      await expect(turn).toContainText('2025-01-15')
      console.log(JSON.stringify({ historicalRequest: '2025-01-15', matchingCharts: report.trendRoundup.records.length }))
    }),
  ])
  for (const check of checks) if (check.status === 'rejected') console.error(check.reason)
  assert.ok(checks.every(check=>check.status === 'fulfilled'), 'The live source/date regressions must pass')
} finally {
  await browser.close()
}
