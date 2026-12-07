import assert from 'node:assert/strict'
import {expect} from '@playwright/test'

export async function openTool(page,name) {
  await page.getByRole('button',{name:'Chat tools',exact:true}).click()
  await page.getByRole('navigation',{name:'Chat tools'}).getByRole('button',{name,exact:true}).click()
}

export async function checkChatDeletion(browser,base){
  const owner=await browser.newContext({viewport:{width:1280,height:850},reducedMotion:'reduce'})
  const outsider=await browser.newContext()
  const page=await owner.newPage()
  const peer=await owner.newPage()
  const request=owner.request
  const nav=page.getByRole('navigation',{name:'Recent chats'})
  const row=title=>nav.locator('.recent-chat-row').filter({has:page.getByRole('button',{name:title,exact:true})})
  const choose=title=>row(title).getByRole('button',{name:'Delete chat',exact:true})
  const dialog=page.getByRole('dialog',{name:'Delete chat?'})
  async function start(title){
    const data={mode:'chat',chatId:crypto.randomUUID(),turnId:crypto.randomUUID(),direction:'CN_US',displayQuery:title,
      query:'Write a caption for a rainy garden.'}
    const response=await request.post(base+'/api/research',{data})
    assert.equal(response.status(),202)
    const ack=await response.json()
    await expect.poll(async()=>(await(await request.get(base+'/api/jobs/'+ack.id)).json()).status,{timeout:15000}).toBe('done')
    return data
  }
  try{
    await request.get(base+'/api/status');await outsider.request.get(base+'/api/status')
    const older=await start('An earlier conversation')
    const current=await start('Current conversation')
    await Promise.all([page.goto(base),peer.goto(base)])
    await page.getByRole('button',{name:current.displayQuery,exact:true}).click()
    await peer.getByRole('button',{name:older.displayQuery,exact:true}).click()
    await expect(peer.locator('.chat-answer')).toBeVisible()
    await page.getByLabel('Product or question').fill('Keep this follow-up draft')
    await choose(older.displayQuery).click()
    await expect(dialog).toContainText(older.displayQuery)
    await expect(dialog.getByRole('button',{name:'Cancel'})).toBeFocused()
    await page.keyboard.press('Escape')
    await expect(dialog).toHaveCount(0)
    await expect(choose(older.displayQuery)).toBeFocused()
    assert.equal((await outsider.request.delete(base+'/api/chats/'+older.chatId)).status(),404)
    await choose(older.displayQuery).click()
    await dialog.getByRole('button',{name:'Delete chat',exact:true}).click()
    await expect(row(older.displayQuery)).toHaveCount(0)
    await expect(peer.locator('.chat-turn')).toHaveCount(0)
    await expect(page.locator('.user-message')).toHaveText(current.displayQuery)
    await expect(page.getByLabel('Product or question')).toHaveValue('Keep this follow-up draft')
    assert.equal((await request.get(base+'/api/chats/'+older.chatId)).status(),404)
    assert.equal((await request.post(base+'/api/research',{data:older})).status(),410)
    await page.setViewportSize({width:390,height:844})
    await page.getByRole('button',{name:'Open navigation'}).click()
    await choose(current.displayQuery).click()
    await dialog.getByRole('button',{name:'Cancel'}).click()
    await expect(choose(current.displayQuery)).toBeVisible()
    await choose(current.displayQuery).click()
    await dialog.getByRole('button',{name:'Delete chat',exact:true}).click()
    await expect(page.locator('.chat-turn')).toHaveCount(0)
    await expect(page.getByLabel('Product or question')).toBeFocused()
    await page.reload();await page.getByRole('button',{name:'Open navigation'}).click()
    await expect(nav).toContainText('Your conversations will appear here.')
    await page.setViewportSize({width:1280,height:850})
    await page.getByRole('button',{name:'New chat',exact:true}).click()
    const slow='Write a caption for a silver river.'
    await page.getByLabel('Product or question').fill(slow)
    const accepted=page.waitForResponse(r=>r.request().method()==='POST' && new URL(r.url()).pathname==='/api/research')
    await page.getByRole('button',{name:'Analyze product'}).click()
    await expect(choose(slow)).toBeDisabled()
    const running=await(await accepted).json()
    assert.equal((await request.delete(base+'/api/chats/'+running.chatId)).status(),409)
    await expect(page.locator('.chat-answer')).toContainText('Silver light',{timeout:15000})
    await expect(choose(slow)).toBeEnabled()
    await choose(slow).click();await dialog.getByRole('button',{name:'Delete chat',exact:true}).click()
    await expect(page.locator('.chat-turn')).toHaveCount(0)
    const list=await(await request.get(base+'/api/chats')).json()
    assert.deepEqual(list.chats,[])
  } finally {await Promise.all([owner.close(),outsider.close()])}
}
