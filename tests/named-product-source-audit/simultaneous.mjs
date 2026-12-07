import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'
import { request } from '@playwright/test'

const baseURL = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud'
const cases = [
  ['Adafruit 4313 display', 'CN_US'],
  ['Smirnoff Vodka 750 mL', 'CN_US'],
  ['stainless steel water bottle', 'CN_US'],
  ['OXO Good Grips Swivel Peeler', 'US_CN'],
]

async function turn(session, query) {
  const { client, chatId, direction } = session
  const submitted = await client.post('/api/research', {
    data: { mode: 'chat', chatId, turnId: randomUUID(), query, direction },
  })
  assert.equal(submitted.status(), 202, query)
  session.created = true
  const { id } = await submitted.json()
  const until = Date.now() + 150000
  while (Date.now() < until) {
    const response = await client.get('/api/jobs/' + id)
    assert.equal(response.status(), 200)
    const job = await response.json()
    assert.notEqual(job.status, 'error', query + ' — ' + job.error)
    if (job.status === 'done') return job
    await delay(750)
  }
  throw new Error('Timed out waiting for ' + query)
}

const sessions = []
try {
  for (const [product, direction] of cases) {
    const client = await request.newContext({ baseURL, extraHTTPHeaders: { Origin: new URL(baseURL).origin } })
    sessions.push({ product, direction, client, chatId: randomUUID(), created: false })
    const policy = await (await client.get('/api/status')).json()
    assert.equal(policy.costPolicy, 'local-only')
    assert.equal(policy.externalAIAvailable, false)
  }
  // Separate browser workspaces submit real lookups before any result is polled to completion.
  const batch = await Promise.allSettled(sessions.map(session => turn(session, session.product)))
  const intervals = []
  for (const [index, outcome] of batch.entries()) {
    if (outcome.status === 'rejected') throw outcome.reason
    const { result, startedAt, finishedAt } = outcome.value
    const { product, direction } = sessions[index]
    assert.equal(result.marketplaceResearch.product, product)
    assert.equal(result.direction, direction)
    assert.equal(result.economicInputs.quantity, 1)
    const facts = (result.sections || []).flatMap(section => section.items || [])
      .filter(row => row.priceRole && row.status === 'sourced')
    for (const row of facts) assert.ok(row.recordUrl && row.checkedAt && row.recordLocator, row.label)
    const suppliers = result.marketplaceResearch.supplierLinks || []
    for (const supplier of suppliers) assert.equal(supplier.status, 'discovery-only')
    if (direction === 'CN_US') assert.ok(result.marketplaceResearch.platforms.some(row => row.platform === 'Made-in-China'))
    intervals.push([Date.parse(startedAt), Date.parse(finishedAt)])
    console.log(JSON.stringify({ product, direction, supplierLeads: suppliers.length,
      facts: facts.slice(0, 7).map(row => ({ label: row.label, value: row.value, source: row.recordUrl })) }))
  }
  assert.ok(intervals.some(([start, end], i) => intervals.slice(i + 1)
    .some(([otherStart, otherEnd]) => Math.max(start, otherStart) < Math.min(end, otherEnd))),
    'Expected overlapping product research across workspaces')
  assert.equal((await sessions[1].client.get('/api/chats/' + sessions[0].chatId)).status(), 404)
  const quote = 'Quantity: 10. Supplier unit price: USD 12. Freight: USD 18 total. Total import charges: USD 7. ' +
    'All 10 units sell at USD 27 per unit. Selling fee rate: 10%. Fulfillment cost USD 1 per sale. ' +
    'All other costs are zero. What is the profit on this order?'
  const followup = await turn(sessions[0], quote)
  assert.match(followup.result.title, /Adafruit 4313 display/i)
  assert.match(followup.result.answer, /USD 145\.00/)
  assert.match(followup.result.answer, /USD 88\.00/)
  console.log('Overlapping name-only lookups, chat isolation and the specified USD 145 landed / USD 88 contribution scenario passed.')
} finally {
  const cleanup = await Promise.allSettled(sessions.map(async ({ client, chatId, created }) => {
    try {
      if (created) assert.equal((await client.delete('/api/chats/' + chatId)).status(), 200)
    } finally {
      await client.dispose()
    }
  }))
  for (const item of cleanup) if (item.status === 'rejected') throw item.reason
}
