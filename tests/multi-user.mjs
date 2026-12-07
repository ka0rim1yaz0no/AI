// Race independent workspaces with distinct expected answers and verify their saved conversations.
import assert from 'node:assert/strict'
import {randomUUID} from 'node:crypto'
import {request} from '@playwright/test'

const baseURL=process.env.AISSISTLY_TEST_URL || 'http://127.0.0.1:8765'
const count=6
const sessions=[]
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms))
const chatId=randomUUID()  // Deliberately the same client-generated name for every workspace.
const started=Date.now()
let peakAhead=0
async function json(session,path,options) {
  const response=options ? await session.post(path,options) : await session.get(path)
  assert.ok(response.ok(),path+' returned '+response.status())
  return response.json()
}
try {
  for(let i=0;i<count;i++)sessions.push(await request.newContext({baseURL}))
  await Promise.all(sessions.map(s=>json(s,'/api/status')))
  await Promise.all(sessions.map(async(s,i)=>{
    const unit=3+i
    const query=`供应商报价：人民币${unit}.00元/件，17件/箱，6箱起订，不含运费。能买80件吗？`
    const packet={mode:'chat',direction:'CN_US',query,chatId,turnId:randomUUID()}
    const job=await json(s,'/api/research',{data:packet})
    peakAhead=Math.max(peakAhead,job.ahead||0)
    let turn
    for(let n=0;n<200;n++){
      const status=await json(s,'/api/jobs/'+job.id)
      assert.notEqual(status.status,'error')
      if(status.status==='done'){turn=status.result;break}
      await sleep(250)
    }
    assert.ok(turn,'Reply timed out')
    assert.ok(turn.answer.includes('CNY '+(unit*102).toFixed(2)),turn.answer)
    assert.equal(turn.economicInputs.moq,102)
    assert.equal(turn.economicInputs.freight,undefined)
    const replay=await json(s,'/api/research',{data:packet})
    assert.equal(replay.id,job.id)
    const saved=await json(s,'/api/chats/'+chatId)
    assert.equal(saved.turns.length,1)
    assert.equal(saved.turns[0].result.answer,turn.answer)
    assert.equal(saved.turns[0].query,query)
    assert.equal((await json(s,'/api/chats')).chats.length,1)
  }))
  console.log(JSON.stringify({simultaneousWorkspaces:count,correctDistinctReplies:count,persistedChats:count,
    duplicateTurns:0,unexpectedErrors:0,elapsedMs:Date.now()-started,peakReportedAhead:peakAhead}))
} finally {
  await Promise.all(sessions.map(s=>s.dispose()))
}
