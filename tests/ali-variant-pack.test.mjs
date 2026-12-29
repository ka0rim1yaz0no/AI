import test from 'node:test'
import assert from 'node:assert/strict'
import {matchesVariant} from '../src/aliVariant.js'

test('model queries default to a single device when the buyer omits pack size',()=>{
  const query={variantQuery:'Example XY-22A-B'}
  const device={title:'Example XY-22A kit',variant:'XY-22A-B'}
  const match=delta=>matchesVariant(query,{...device,...delta})
  assert.ok(match({}))
  assert.ok(match({variant:'XY-22A-B / 1pc',title:'Example XY-22A 1pc or 2pcs'}))
  assert.ok(match({variant:'XY-22A-B / US plug'}))
  assert.ok(match({packQuantity:1}))
  for(const delta of [{variant:'XY-22A-B / 2pcs'},{variant:'XY-22A-B pack of 3'},
    {title:'Example XY-22A 2-pack'},{packQuantity:2},{variant:'XY-22A-B / 1pc',packQuantity:2},
    {variant:'XY-22A-B / 1pc or 2pcs'},{variant:'XY-22A-B / 2-1pcs'},
    {title:'Example XY-22A kit 2/1pc'}]){
    assert.equal(match(delta),false,JSON.stringify(delta))
  }
  assert.ok(matchesVariant({variantQuery:'Example XY-22A-B 2pcs'},{...device,variant:'XY-22A-B / 2pcs'}))
  assert.ok(matchesVariant({variantQuery:'packing cubes'},{title:'Packing cubes',variant:'6 pcs'}))
})
