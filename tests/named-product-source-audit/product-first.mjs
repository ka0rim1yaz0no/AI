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

try {
  const results = await Promise.allSettled([
    withChat(async ({ page, ask, send, lastTurn }) => {
      const report = await ask('give me the worth it to invest in bag category')
      assert.ok(report.categoryShortlist?.label)
      const choices = report.productCandidates
      assert.ok(choices.length >= 2)
      assert.equal(report.investmentContext.selected, null)
      const first = lastTurn()
      await expect(first.getByRole('table', { name: 'Product data' })).toHaveCount(0)
      for (const { name, reason } of choices) {
        await expect(first.getByRole('heading', { name, exact: true, level: 3 })).toBeVisible()
        await expect(first.getByText(reason, { exact: true })).toBeVisible()
      }
      const selected = choices[1].name
      const followup = await send(() => first.getByRole('button', { name: `Estimate cost and profit for ${selected}`, exact: true }).click())
      assert.equal(followup.productOverview.name, selected)
      await expectProductFirst(lastTurn(), selected)
      await page.reload()
      await expectProductFirst(lastTurn(), selected)
      console.log(JSON.stringify({ category: report.categoryShortlist.label, choices, selected, direction: followup.direction }))
    }),
    withChat(async ({ ask, lastTurn }) => {
      const report = await ask('Recommend products to invest in the kitchen category')
      assert.ok(report.categoryShortlist?.label)
      assert.ok(report.productCandidates.length >= 2)
      await expect(lastTurn().getByRole('table', { name: 'Product data' })).toHaveCount(0)
      await expect(lastTurn().getByRole('heading', { name: report.productCandidates[0].name, exact: true, level: 3 })).toBeVisible()
      console.log(JSON.stringify({ category: report.categoryShortlist.label, choices: report.productCandidates.map(row => row.name) }))
    }),
    withChat(async ({ ask, lastTurn }) => {
      const report = await ask('MoveArtly Wavecrest wooden whale automaton')
      const name = report.productOverview.name
      assert.match(name, /Wavecrest/)
      assert.ok(!report.categoryShortlist)
      await expectProductFirst(lastTurn(), name)
      console.log(JSON.stringify({ named: name, assessment: report.productOverview.assessment }))
    }),
  ])
  for (const result of results) if (result.status === 'rejected') console.error(result.reason)
  assert.ok(results.every(result => result.status === 'fulfilled'), 'All product-first browser checks must pass')
} finally {
  await browser.close()
}
