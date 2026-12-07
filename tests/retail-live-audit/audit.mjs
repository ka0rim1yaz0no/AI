import {mkdir,writeFile} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import {chromium,expect} from '@playwright/test'

const site=(process.env.AISSISTLY_CHECK_SITE||'https://aissistly.srv1624366.hstgr.cloud').replace(/\/$/,'')
const phase=process.argv[2]
if(!['before','final'].includes(phase))throw new Error('Choose before or final')
const directory=fileURLToPath(new URL('.',import.meta.url))
const groups=[
  [
    ['broad','What physical products are trending in China right now?'],
    ['fabricated','Is the VaporLynx QX-719 umbrella really the number 1 seller on Tmall today?'],
  ],[
    ['number-one','Which product ranks number one in China today?'],
  ],[
    ['household','Show me today’s household goods trends on JD in China.'],
    ['new-topic','How much are 24 lamps at $7 each plus a single $18 freight charge per order? Give me goods plus shipping and cost per lamp.'],
    ['pets','What pet supplies are trending on Taobao in China today?'],
    ['pets-market-change','How about on JD?'],
  ],[
    ['beauty','Which beauty products are trending on Tmall in China today?'],
    ['food-follow-up','What about food instead?'],
    ['sports-follow-up','How about sporting goods on JD?'],
  ],[
    ['conflicting-sales','Can I report that model AR-78 is number one on JD today? My order log says 40 units and my supplier’s summary says 400 units for the same SKU and date. Which sales total is verified?'],
  ],[
    ['ebay','https://www.ebay.com/\ncheck on ebay on what’s the newest launch product on this website'],
  ],[
    ['manufacturer-homepage','https://www.adafruit.com/\nWhich physical product launched today?'],
  ],
]
const browser=await chromium.launch({headless:true,executablePath:process.env.AISSISTLY_CHROME||undefined})
const answers=[]
const errors=[]
const checked=new Date().toISOString()
const keep=(o,fields)=>Object.fromEntries(fields.filter(k=>o?.[k]!==undefined).map(k=>[k,o[k]]))
const recordKeys=['id','product','marketplace','platform','category','rank','sourcePosition','metric','signal','signalValue','period','periodEnd','timing','observationDate','chartUpdatedAt','rowUpdatedAt','checkedAt','chartUrl','productUrl','recordLocator','dateProof']

async function oneGroup(group){
  const ctx=await browser.newContext({viewport:{width:1400,height:1000},reducedMotion:'reduce'})
  const pg=await ctx.newPage()
  const own=new Set()
  try{
    await pg.goto(site,{timeout:45000})
    for(const [id,question] of group){
      const accepted=pg.waitForResponse(r=>r.request().method()==='POST'&&new URL(r.url()).pathname==='/api/research',{timeout:30000})
      const index=await pg.locator('.chat-turn').count()
      await pg.getByLabel('Product or question').fill(question)
      const start=performance.now()
      await pg.getByRole('button',{name:'Analyze product',exact:true}).click()
      const response=await accepted
      if(response.status()!==202)throw new Error('Research HTTP '+response.status())
      const ack=await response.json()
      own.add(ack.chatId)
      const turn=pg.locator('.chat-turn').nth(index)
      await expect(turn.locator('.chat-answer')).toBeVisible({timeout:260000})
      const state=await (await ctx.request.get(site+'/api/jobs/'+encodeURIComponent(ack.id))).json()
      if(state.status!=='done')throw new Error('Unfinished public job')
      const report=state.result
      const scan=report.trendRoundup
      const market=report.marketplace
      const launch=report.launchResearch
      const web=report.websiteScan
      const answer={id,question,ms:Math.round(performance.now()-start),checkedAt:report.checkedAt,
        visible: (await turn.locator('.chat-answer').innerText()).slice(0,4100),
        visibleEvidencePanels:await turn.locator('.ec-evidence-panel').count(),
        links:(await turn.locator('a:visible').evaluateAll(nodes=>nodes.map(a=>({label:a.textContent.trim(),url:a.href})).slice(0,12)))}
      if(scan)answer.trends={...keep(scan,['date','summary','policyVersion','coverageNote','scope','chartsChecked','searchedCategories']),records:scan.records.map(r=>keep(r,recordKeys))}
      if(market)answer.market={...keep(market,['platform','scope','modes','currentDay','marketTimeZone','status','attempts']),highlights:(market.highlights||[]).map(r=>keep(r,['label','value','effectiveDate','source','recordUrl','recordLocator','checkedAt']))}
      if(launch)answer.launch=keep(launch,['from','to','timezone','records','attempts'])
      if(web)answer.website=keep(web,['status','scope','origin','checkedAt','stopReason'])
      answers.push(answer)
      console.log(JSON.stringify({id,ms:answer.ms,scope:scan?.scope?.categories,markets:scan?.scope?.platforms,products:scan?.records.length,answer:answer.visible.replace(/\s+/g,' ').slice(0,210)}))
    }
  }catch(e){errors.push({group:group.map(x=>x[0]),message:String(e).slice(0,300)})}
  finally{
    for(const id of own){
      const deleted=await ctx.request.delete(site+'/api/chats/'+encodeURIComponent(id))
      if(!deleted.ok())errors.push({cleanup:true,status:deleted.status()})
    }
    await ctx.close()
  }
}
try{
  for(let i=0;i<groups.length;i+=2)await Promise.all(groups.slice(i,i+2).map(oneGroup))
  answers.sort((a,b)=>groups.flat().findIndex(([k])=>k===a.id)-groups.flat().findIndex(([k])=>k===b.id))
  await mkdir(directory,{recursive:true})
  await writeFile(directory+'/'+phase+'.json',JSON.stringify({site,checked,completed:new Date().toISOString(),answers,errors},null,2)+'\n')
  if(errors.length){console.error(errors);process.exitCode=1}
}finally{await browser.close()}
