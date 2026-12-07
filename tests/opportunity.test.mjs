import test from 'node:test'
import assert from 'node:assert/strict'
import {factors,opportunityScore} from '../src/opportunityScoring.js'

test('unknown factors, all-zero weights and expired reviews cannot produce a composite',()=>{
  assert.equal(opportunityScore({}, {}, 0, '2026-12-08').score,null)
  const disabled=Object.fromEntries(factors.map(([key])=>[key,{weight:0}]))
  assert.equal(opportunityScore(disabled, {}, 5, '2026-12-08').score,null)
  const settings={...disabled,demand:{weight:3,score:90,reference:'Dated fixture',reason:'Matched completed observations',
    reviewedOn:'2026-12-01',validThrough:'2026-12-07'}}
  assert.equal(opportunityScore(settings, {}, 5, '2026-12-08').score,null)
})

test('weights, documented findings and the active financial scenario determine points',()=>{
  const settings=Object.fromEntries(factors.map(([key])=>[key,{weight:0}]))
  settings.capital={weight:1}
  settings.margin={weight:2}
  settings.demand={weight:1,score:80,reference:'Fixture report',reason:'Scope fits',reviewedOn:'2026-12-07',validThrough:'2026-12-09'}
  const result=opportunityScore(settings,{margin:10,target:20,available:150,upfront:100,issues:[]},3,'2026-12-08')
  assert.equal(result.coverage,100)
  assert.equal(result.score,70)
  assert.equal(result.rows.find(r=>r.key==='demand').points,20)
})
