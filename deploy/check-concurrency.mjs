import assert from 'node:assert/strict';
import { chromium, expect } from '@playwright/test';

const address = process.env.AISSISTLY_CHECK_SITE || 'https://aissistly.srv1624366.hstgr.cloud';
const expectedModelConcurrency = Number(process.env.AISSISTLY_CHECK_MODEL_CONCURRENCY || 2);
const browser = await chromium.launch({
  executablePath: process.env.AISSISTLY_CHROME || undefined,
  headless: true,
});
const clients = await Promise.all([1, 2].map(() => browser.newContext({
  reducedMotion: 'reduce', viewport: { width: 1400, height: 960 },
})));
const pages = await Promise.all(clients.map(context => context.newPage()));

async function send(page, query) {
  await page.getByLabel('Product or question').fill(query);
  const accepted = page.waitForResponse(response => new URL(response.url()).pathname === '/api/research'
    && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Analyze product' }).click();
  const response = await accepted;
  assert.equal(response.status(), 202);
  return { ack: await response.json(), request: response.request().postDataJSON() };
}
async function json(context, path) {
  const response = await context.request.get(address + path);
  assert.equal(response.status(), 200);
  return response.json();
}
async function done(page, pattern) {
  await expect(page.locator('.chat-answer').last()).toContainText(pattern, { timeout: 360000 });
}

const quotes = [
  '100 mugs at $3 each plus $45 shipping: what is the goods and shipping cost per mug?',
  '50 bottles at $4 each plus $15 shipping: what is the goods and shipping cost per bottle?',
];
const amounts = [/\$3\.45/, /\$4\.30/];
try {
  await Promise.all(pages.map(page => page.goto(address)));
  const configs = await Promise.all(clients.map(client => json(client, '/api/status')));
  for (const config of configs) {
    assert.equal(config.researchWorkers, 3);
    assert.equal(config.modelConcurrency, expectedModelConcurrency);
  }
  const [a, b] = pages;
  const submissions = await Promise.all(pages.map((page, i) => send(page, quotes[i])));
  const [x, y] = submissions.map(item => item.ack);
  assert.notEqual(x.id, y.id);
  assert.equal((await clients[1].request.get(address + '/api/chats/' + x.chatId)).status(), 404);
  assert.equal((await clients[0].request.get(address + '/api/jobs/' + y.id)).status(), 404);

  await a.getByRole('button', { name: 'New chat', exact:true }).click();
  await expect(a.locator('.chat-answer')).toHaveCount(0);
  const other = await send(a, 'Explain in one sentence which planet is known as the Red Planet.');
  assert.notEqual(other.ack.chatId, x.chatId);
  await a.reload();
  await done(a, /Mars/i);
  assert.doesNotMatch(await a.locator('.chat-answer').innerText(), amounts[0]);
  await a.getByRole('navigation', { name: 'Recent chats' }).getByRole('button', { name: /100 mugs/ }).click();
  await Promise.all(pages.map((page, i) => done(page, amounts[i])));
  const jobs = await Promise.all(clients.map((client, i) => json(client, '/api/jobs/' + submissions[i].ack.id)));
  const overlap = Math.min(...jobs.map(j => Date.parse(j.finishedAt))) - Math.max(...jobs.map(j => Date.parse(j.startedAt)));
  assert.ok(overlap > 0, 'The two completed public jobs must show overlapping execution time');
  assert.match(jobs[0].result.answer, /\$345(?:\.00)?/);
  assert.match(jobs[1].result.answer, /\$215(?:\.00)?/);
  console.log('Simultaneous independent public jobs:', JSON.stringify(jobs.map(j => ({
    started: j.startedAt, finished: j.finishedAt, reply: j.result.answer.slice(0,300),
  }))), 'overlap-ms', overlap);
  const duplicate = await clients[0].request.post(address + '/api/research', { data: submissions[0].request });
  assert.equal(duplicate.status(), 202);
  assert.equal((await duplicate.json()).id, x.id);
  const detail = await json(clients[0], '/api/chats/' + x.chatId);
  assert.equal(detail.turnCount, 1);
  assert.equal(detail.turns[0].result.answer, jobs[0].result.answer);
  assert.deepEqual((await json(clients[1], '/api/chats')).chats.map(c => c.id), [y.chatId]);
  await b.reload();
  await done(b, amounts[1]);
  assert.doesNotMatch(await b.locator('.chat-answer').innerText(), amounts[0]);
  console.log('Reload, navigation, saved answers, idempotent replay and two-workspace ownership passed.');
  for (const [i, id] of [[0, x.chatId], [0, other.ack.chatId], [1, y.chatId]]) {
    assert.equal((await clients[i].request.delete(address + '/api/chats/' + id)).status(), 200);
  }
} finally {
  await browser.close();
}
