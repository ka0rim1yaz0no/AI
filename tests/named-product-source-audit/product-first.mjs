import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { chromium, expect } from '@playwright/test'

const site = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud'
const chrome = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const browser = await chromium.launch({
  executablePath: process.env.AISSISTLY_CHROME || (existsSync(chrome) ? chrome : undefined),
  headless: true,
})

async function withChat(check) {
  const context = await browser.newContext({ reducedMotion: 'reduce' })
  let chatId
  try {
    const page = await context.newPage()
    await page.goto(site)
    const lastTurn = () => page.getByRole('article', { name: 'Conversation turn' }).last()
    async function send(action) {
      const [response] = await Promise.all([
        page.waitForResponse(r => new URL(r.url()).pathname === '/api/research' && r.request().method() === 'POST'),
        action(),
      ])
      assert.equal(response.status(), 202)
      const job = await response.json()
      chatId = job.chatId
      let completed
      await expect.poll(async () => {
        completed = await (await context.request.get(`${site}/api/jobs/${job.id}`)).json()
        return completed.status
      }, { timeout: 220000, intervals: [1000, 2500, 5000] }).toMatch(/^(?:done|error)$/)
      assert.equal(completed.status, 'done', completed.error)
      return completed.result
    }
    async function ask(prompt) {
      await page.getByLabel('Product or question').fill(prompt)
      return send(() => page.getByRole('button', { name: 'Analyze product', exact: true }).click())
    }
    await check({ page, ask, send, lastTurn })
  } finally {
    if (chatId) {
      const deleted = await context.request.delete(`${site}/api/chats/${chatId}`)
      if (!deleted.ok()) console.error(`Could not clean up the isolated check (${deleted.status()})`)
    }
    await context.close()
  }
}

async function expectProductFirst(turn, name) {
  const heading = turn.getByRole('heading', { name, exact: true, level: 2 })
  await expect(heading).toBeVisible({ timeout: 30000 })
  await expect(turn.getByRole('table', { name: 'Product data' })).toBeVisible()
  assert.ok(await heading.evaluate(element => {
    const table = element.closest('.answer-body').querySelector('table[aria-label="Product data"]')
    return Boolean(element.compareDocumentPosition(table) & Node.DOCUMENT_POSITION_FOLLOWING)
  }))
}

async function expectRecommendation(turn, report) {
  const recommended = report.productCandidates[report.categoryShortlist.recommendedIndex]
  assert.ok(recommended?.name)
  assert.equal(report.investmentContext.selected, null)
  const heading = turn.getByRole('heading', { name: recommended.name, exact: true, level: 2 })
  await expect(heading).toBeVisible({ timeout: 30000 })
  await expect(turn.locator('.answer-body h2').first()).toHaveText(recommended.name)
  await expect(turn.getByText(recommended.reason, { exact: true })).toBeVisible()
  await expect(turn.getByRole('table', { name: 'Product data' })).toHaveCount(0)
  return recommended
}

try {
  const results = await Promise.allSettled([
    withChat(async ({ page, ask, send, lastTurn }) => {
      const report = await ask('give me the worth it to invest in bag category')
      const choices = report.productCandidates
      assert.ok(choices.length >= 2)
      const first = lastTurn()
      const recommended = await expectRecommendation(first, report)
      const alternatives = first.locator('.product-shortlist-alternatives')
      const selected = choices.find(candidate => candidate.name !== recommended.name).name
      assert.ok(choices.some(candidate => candidate.observedPrice?.recordUrl?.includes('shop.beelle.cn/products/')),
        'At least one current seller listing should be opened for the bag category')
      const alternative = first.getByRole('button', { name: `Estimate cost and profit for ${selected}`, exact: true })
      await expect(alternative).toBeHidden()
      await alternatives.getByText('Other products to compare', { exact: true }).click()
      await expect(alternative).toBeVisible()
      const followup = await send(() => alternative.click())
      assert.equal(followup.productOverview.name, selected)
      await expectProductFirst(lastTurn(), selected)
      const observations = followup.productEvidence.observations.filter(row => row.sourceName === 'BEELLE')
      assert.ok(observations.some(row => row.amount && row.recordLocator && row.observationDate && row.quantity === 1),
        'Selected bag has a dated merchandise price')
      assert.ok(followup.productEvidence.facts.some(row => row.priceRole === 'merchant-dispatch-terms' && row.importChargesPaidBy === 'buyer'))
      assert.ok(!followup.productEvidence.facts.some(row => row.priceRole === 'exact-international-freight'
        && row.sourceName === 'BEELLE' && !row.amount))
      await expect(lastTurn().getByRole('row', { name: /Mainland China sellers/ })).toContainText('BEELLE')
      await expect(lastTurn().getByRole('row', { name: /Import freight/ })).toContainText('No destination-specific freight published')
      await page.reload()
      await expectProductFirst(lastTurn(), selected)
      console.log(JSON.stringify({ category: report.categoryShortlist.label, recommended: recommended.name, selected }))
    }),
    withChat(async ({ ask, lastTurn }) => {
      const report = await ask('Suggest a product to import from China')
      const recommended = await expectRecommendation(lastTurn(), report)
      const followup = await ask('Show me the table')
      assert.equal(followup.productOverview.name, recommended.name)
      await expectProductFirst(lastTurn(), recommended.name)
      console.log(JSON.stringify({ openEndedPrompt: true, recommended: recommended.name, tableAfterRequest: true }))
    }),
    withChat(async ({ ask, lastTurn }) => {
      const report = await ask('MoveArtly Wavecrest wooden whale automaton')
      const name = report.productOverview.name
      assert.match(name, /Wavecrest/)
      assert.ok(!report.categoryShortlist)
      await expectProductFirst(lastTurn(), name)
      const combined = await ask('Recommend a product first and then show me the table')
      assert.match(combined.productOverview.name, /B-455|Wavecrest/)
      assert.match(combined.productOverview.assessment, /laptop sleeve|kinetic desk ornament/)
      await expectProductFirst(lastTurn(), combined.productOverview.name)
      console.log(JSON.stringify({ named: name, oneTurnRecommendation: combined.productOverview.name }))
    }),
  ])
  for (const result of results) if (result.status === 'rejected') console.error(result.reason)
  assert.ok(results.every(result => result.status === 'fulfilled'), 'All product-first browser checks must pass')
  await withChat(async ({ ask, lastTurn }) => {
    const report = await ask('Recommend backpacks, budget USD 16, quantity 1, target margin 30%')
    const recommended = await expectRecommendation(lastTurn(), report)
    assert.match(recommended.name, /B-440/)
    assert.match(report.categoryShortlist.guidance, /USD 1.00/)
    const table = await ask('Show me the table')
    assert.equal(table.productOverview.name, recommended.name)
    await expectProductFirst(lastTurn(), recommended.name)
    const floor = table.sections.flatMap(section=>section.items).find(row=>row.label === 'Goods-only resale floor at your target margin')
    assert.equal(floor?.value, 'USD 21.43')
    await expect(lastTurn().getByRole('row', { name: /Projected profit/ })).toContainText('USD 21.43')
    console.log(JSON.stringify({ budget: 'USD 16', recommended: recommended.name, targetMarginFloorBeforeOtherCosts: floor.value }))
  })
} finally {
  await browser.close()
}
