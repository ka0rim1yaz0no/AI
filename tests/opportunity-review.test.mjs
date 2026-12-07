import assert from 'node:assert/strict'
import test from 'node:test'
import {factors,opportunityScore} from '../src/opportunityScoring.js'
import {refreshedReport} from '../src/refresh.js'

const asOf='2026-12-08'
const onlyDemand=Object.fromEntries(factors.map(([key])=>[key,{weight:0}]))
const review={weight:3,score:80,reference:'Order book Q4',reason:'Same SKU and buyer market',reviewedOn:asOf,validThrough:'2026-12-31'}
const scoreFor=record=>opportunityScore({...onlyDemand,demand:record},{},0,asOf).score

test('a review needs real dates, a specific source and a valid numeric rating',()=>{
  assert.equal(scoreFor(review),80)
  for (const invalid of [{validThrough:'tomorrow'},{reviewedOn:'2026-11-31'},{validThrough:'2026-12-07'},
    {reference:'https://example.org/'},{score:'   '},{score:[]},{reference:123},{reason:review.reference}]) {
    assert.equal(scoreFor({...review,...invalid}),null)
  }
})

test('refresh keeps weights and requires a new decision on saved factor findings',()=>{
  const previous={direction:'CN_US',title:'Fixture',opportunity:{Base:{demand:review}}}
  const next={direction:'CN_US',title:'Fixture'}
  const result=refreshedReport(previous,next)
  const updated=result.opportunity.Base.demand
  assert.equal(updated.weight,3)
  assert.equal(scoreFor(updated),null)
  assert.equal(scoreFor({...updated,reviewRequired:false}),80)
  assert.equal(previous.opportunity.Base.demand.reviewRequired,undefined)
  assert.equal(refreshedReport(previous,{...next,direction:'US_CN'}).opportunity,undefined)
})
