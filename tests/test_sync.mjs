import {readFileSync} from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
import assert from 'node:assert/strict';
const source=readFileSync(new URL('../dist/app.js',import.meta.url),'utf8');
const syncSource=source.slice(source.indexOf('function positionFor('),source.indexOf('function orderByLastPlayed('));
const id='a'.repeat(32);
function client({local={},remote={},active=null,gate=Promise.resolve()}={}) {
  const storage=new Map(Object.entries(local).map(([key,value])=>[`position:${key}`,value]));
  const requests=[];
  const context={AbortSignal,book:active,$:()=>({value:'1.5'}),readStored:(key,fallback)=>storage.get(key)??fallback,writeStored:(key,value)=>storage.set(key,value),localStorage:{get length(){return storage.size;},key:i=>[...storage.keys()][i]},async fetch(url,options){requests.push({url,options});await gate;return {ok:true,json:async()=>remote};}};
  const api=vm.runInNewContext(`${syncSource};({syncPositions,flushCurrentPosition})`,context);
  return {...api,storage,requests};
}
test('Opening while a position fetch is running waits for that same request',async()=>{
  let release;const gate=new Promise(resolve=>release=resolve),c=client({remote:{[id]:{updatedAt:20,chapter:2}},gate});
  const first=c.syncPositions(),second=c.syncPositions(true);assert.equal(first,second);assert.equal(c.requests.length,1);
  release();await second;assert.equal(c.storage.get(`position:${id}`).chapter,2);
});
test('Remote progress cannot jump the book currently being read',async()=>{
  const c=client({local:{[id]:{updatedAt:10,chapter:0}},remote:{[id]:{updatedAt:20,chapter:2}},active:{id}});
  await c.syncPositions(true);assert.equal(c.storage.get(`position:${id}`).chapter,0);assert.equal(c.requests.length,1);
});
test('Latest local rewind is sent with its saved speed',async()=>{
  const c=client({local:{[id]:{updatedAt:20,lastPlayed:20,chapter:0,time:2,percent:1,speed:2}},remote:{[id]:{updatedAt:10,chapter:2}}});
  await c.syncPositions(true);const write=c.requests.find(r=>r.options?.method==='PUT');assert.ok(write);
  assert.equal(JSON.parse(write.options.body).chapter,0);assert.equal(JSON.parse(write.options.body).speed,2);
});
test('Pause and page exit can flush progress without waiting for the polling interval',async()=>{
  const c=client({local:{[id]:{updatedAt:20,chapter:1,percent:50}},active:{id}});
  await c.flushCurrentPosition();assert.equal(c.requests.length,1);assert.equal(c.requests[0].options.keepalive,true);
});
