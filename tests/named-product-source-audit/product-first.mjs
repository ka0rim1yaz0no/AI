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
  const recommended = report.productCandidates[report.categoryShortlist.featuredIndex]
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
  await withChat(async ({ ask, send, lastTurn, page }) => {
    const report = await ask('Recommend backpacks, budget USD 16, quantity 1, target margin 30%')
    const recommended = await expectRecommendation(lastTurn(), report)
    assert.match(recommended.name, /B-440/)
    assert.match(report.categoryShortlist.guidance, /USD 1.00/)
    assert.equal(report.categoryShortlist.recommendedIndex, null)
    assert.equal(recommended.profitScreen.status, 'pending')
    await expect(lastTurn().getByRole('region', { name: 'Products to investigate' })).toContainText('USD 21.43')
    const rescreen = await ask('the suggest product should be profitable as well')
    assert.equal(rescreen.categoryShortlist.category, 'backpacks')
    assert.equal(rescreen.categoryShortlist.recommendedIndex, null)
    assert.equal(rescreen.investmentContext.fields.target.amount, '30')
    await expect(lastTurn()).toContainText('No product on this shortlist has enough evidence to recommend on profit')
    const table = await ask('Show me the table')
    assert.equal(table.productOverview.name, recommended.name)
    await expectProductFirst(lastTurn(), recommended.name)
    const floor = table.sections.flatMap(section=>section.items).find(row=>row.label === 'Goods-only resale floor at your target margin')
    assert.equal(floor?.value, 'USD 21.43')
    await expect(lastTurn().getByRole('row', { name: /Projected profit/ })).toContainText('USD 21.43')
    const decision = lastTurn().getByRole('region', { name: 'Import decision' })
    await expect(decision).toBeVisible()
    await expect(decision).toContainText('USD 21.43')
    await decision.getByText('Try a resale price', { exact: true }).click()
    await decision.getByLabel('Resale price per unit (USD)', { exact: true }).fill('35')
    await decision.getByLabel('Target margin % Optional', { exact: true }).fill('30')
    const scenario = await send(() => decision.getByRole('button', { name: 'Calculate scenario', exact: true }).click())
    assert.equal(scenario.productOverview.name, recommended.name)
    const headroom = scenario.importDecision.figures.find(figure=>figure.value === 'USD 9.50')
    assert.ok(headroom?.calculationInputs?.length >= 2)
    assert.notEqual(scenario.importDecision.status, 'modeled-profit')
    const analysis = lastTurn().getByRole('region', { name: 'Import decision' })
    await expect(analysis).toContainText('USD 9.50')
    const evidence = analysis.getByLabel(`View evidence for ${headroom.label}`, { exact: true })
    await evidence.click()
    await expect(analysis.getByText(/\(1 − 30(?:\.0)?%\)/)).toBeVisible()
    await evidence.click()
    await page.setViewportSize({ width: 385, height: 840 })
    await expect(analysis).toBeVisible()
    const box = await analysis.boundingBox()
    assert.ok(box && box.x >= 0 && box.x + box.width <= 386)
    if (process.env.AISSISTLY_DECISION_SCREENSHOT) await analysis.screenshot({ path: process.env.AISSISTLY_DECISION_SCREENSHOT })
    console.log(JSON.stringify({ budget: 'USD 16', recommended: recommended.name, targetMarginFloorBeforeOtherCosts: floor.value,
      remainingCostAtResalePrice35AndTarget30: headroom.value, mobile: true }))
  })
  await withChat(async ({ ask, lastTurn }) => {
    const report = await ask('What is my profit importing glass garden markers? Quantity: 10. Supplier unit price USD 12. Freight USD 18 total. Total import charges USD 7. All 10 units sell at USD 27 per unit. Selling fee rate 10%. Fulfillment cost USD 1 per sale. All other costs are zero.')
    assert.equal(report.importDecision.status, 'modeled-profit')
    assert.ok(report.importDecision.figures.some(figure=>figure.value === 'USD 88.00'))
    assert.ok(report.importDecision.figures.some(figure=>figure.value === 'USD 145.00'))
    const decision = lastTurn().getByRole('region', { name: 'Import decision' })
    await expect(decision).toContainText('USD 88.00')
    await expect(decision).toContainText('USD 145.00')
    console.log(JSON.stringify({ completeModeledOrder: true, landed: 'USD 145.00', contribution: 'USD 88.00' }))
  })
  await withChat(async ({ ask, lastTurn }) => {
    const mixed = await ask('Recommend products in kitchen and pet supplies')
    assert.equal(mixed.categoryShortlist.category, 'kitchen + pets')
    assert.equal(mixed.productCandidates.length, 2)
    assert.ok(mixed.productCandidates.every(idea=>idea.recordUrl && !idea.observedPrice))
    for (const idea of mixed.productCandidates) {
      await expect(lastTurn().getByRole('heading', { name: idea.name, exact: true })).toBeVisible()
    }
    const extended = await ask('BEELLE B-68-BLK')
    const offer = extended.productEvidence.observations.find(row=>row.sku === 'B-68-BLK' && row.sourceName === 'BEELLE')
    assert.equal(offer?.value, 'USD 6.00')
    assert.ok(offer?.purchaseVariantVerified)
    await expect(lastTurn().getByRole('region', { name: 'Import decision' })).toContainText('USD 6.00')
    console.log(JSON.stringify({ mixedCategories: mixed.productCandidates.map(row=>row.name), verifiedSKU: offer.sku, goods: offer.value }))
  })
  await withChat(async ({ ask, lastTurn }) => {
    const reverse = await ask('Recommend electronics to import to China')
    assert.equal(reverse.direction, 'US_CN')
    const candidate = reverse.productCandidates.find(idea=>idea.sourceName === 'OSH Park')
    assert.match(candidate?.observedPrice?.value || '', /USD 2.50 per set of 3/)
    assert.equal(candidate?.beforeDutySubtotal?.value, 'USD 2.50')
    await expect(lastTurn().getByText(/goods and published shipping\. Import charges are separate/)).toBeVisible()
    console.log(JSON.stringify({ reverseRoute: true, product: candidate.name, subtotalBeforeImportCharges: candidate.beforeDutySubtotal.value }))
  })
} finally {
  await browser.close()
}
