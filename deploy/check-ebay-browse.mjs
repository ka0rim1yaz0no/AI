import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { setTimeout as delay } from 'node:timers/promises'

const site = new URL(process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud').origin
const requireBrowse = process.argv.includes('--require-browse')
let cookie

async function api(path, method = 'GET', data) {
  const response = await fetch(site + path, {
    method, headers: { ...(cookie && { cookie }), ...(data && { 'Content-Type': 'application/json' }) },
    body: data && JSON.stringify(data), redirect: 'error', signal: AbortSignal.timeout(15000),
  })
  cookie ||= response.headers.get('set-cookie')?.split(';')[0]
  assert.ok(response.ok, `${method} ${path} returned HTTP ${response.status}`)
  return response.json()
}

async function sample(category) {
  const chatId = randomUUID()
  let terminal = false
  const job = await api('/api/research', 'POST', {
    mode: 'chat', chatId, turnId: randomUUID(), direction: 'CN_US', allowExternalAi: false,
    query: `Compare estimated units sold for ${category} on eBay`,
  })
  try {
    const deadline = Date.now() + 60000
    while (Date.now() < deadline) {
      const update = await api('/api/jobs/' + job.id)
      terminal = ['done', 'error'].includes(update.status)
      if (update.status === 'error') throw Error(`${category}: live research failed`)
      if (update.status === 'done') return update.result.marketplace
      await delay(500)
    }
    throw Error(`${category}: live research timed out`)
  } finally {
    if (terminal) await api('/api/chats/' + chatId, 'DELETE')
  }
}

const settings = await api('/api/status')
assert.equal(settings.costPolicy, 'local-only')
assert.equal(settings.externalAIAvailable, false)
assert.ok(cookie, 'The app must create an isolated test workspace')

const categories = ['cordless drills', 'fishing reels', 'espresso machines']
const results = await Promise.allSettled(categories.map(sample))
const fields = new Set()
let browseCategories = 0
let chartCategories = 0

for (const [index, check] of results.entries()) {
  if (check.status === 'rejected') {
    console.error(check.reason.message)
    continue
  }
  const market = check.value
  assert.equal(market?.platform, 'eBay')
  const charts = market.categoryRanking?.records || []
  if (charts.length) chartCategories++
  for (const row of charts) {
    assert.ok(row.checkedAt && row.recordLocator && row.chartUrl)
    console.log(JSON.stringify({ category: row.category, product: row.product, chart: row.chartUrl,
      observedAt: row.checkedAt, rank: row.rank, locator: row.recordLocator }))
  }
  const listings = market.listingSample?.items || []
  if (listings.length) browseCategories++
  for (const item of listings) {
    assert.match(item.productUrl, /^https:\/\/www\.ebay\.com\/itm\/\d+$/)
    for (const figure of item.evidence) {
      assert.match(figure.recordUrl, /^https:\/\/api\.ebay\.com\/buy\/browse\/v1\/item\//)
      assert.ok(figure.recordLocator && figure.checkedAt && figure.observationDate && figure.variant)
      if (figure.status === 'sourced') fields.add(figure.label)
      console.log(JSON.stringify({ listing: item.productUrl, category: item.category, label: figure.label,
        value: figure.value, conditions: figure.conditions, observedAt: figure.checkedAt,
        record: figure.recordUrl, locator: figure.recordLocator }))
    }
  }
  if (!listings.length) {
    const browse = (market.attempts || []).filter(row => row.url?.startsWith('https://api.ebay.com/'))
    console.log(JSON.stringify({ category: categories[index], browse: browse.length ? browse.map(row => row.reason) : 'No Browse lookup attempted' }))
  }
}

console.log(`Verified public charts in ${chartCategories} categories. Browse listing evidence in ${browseCategories} categories.`)
if (requireBrowse) {
  assert.ok(browseCategories >= 2, 'Production Browse must return exact listings in at least two categories')
  for (const label of ['Asking price', 'Buyer shipping to ZIP 10001', 'Estimated sold']) {
    assert.ok(fields.has(label), `Live Browse result did not provide ${label}`)
  }
} else {
  assert.ok(chartCategories >= 2 || browseCategories >= 2, 'Verify live evidence in at least two categories')
}
