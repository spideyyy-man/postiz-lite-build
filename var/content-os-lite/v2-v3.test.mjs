import assert from 'node:assert/strict';
import {createSingleFlight,shouldStartMcp} from '../../libraries/nestjs-libraries/src/chat/lite-single-flight.ts';
import {planWorkers} from './adaptive-plan.mjs';
let calls=0;const f=createSingleFlight();const factory=async()=>{calls++;return {ok:true}};
const r=await Promise.all(Array.from({length:20},()=>f.get(factory)));
assert.equal(calls,1);assert(r.every(x=>x===r[0]));
const retry=createSingleFlight();await assert.rejects(retry.get(async()=>{throw Error('fixture')}));assert.equal(await retry.get(async()=>42),42);
assert(shouldStartMcp({}));assert(shouldStartMcp({CONTENT_OS_LITE_MCP:'off'}));assert(!shouldStartMcp({CONTENT_OS_LITE:'true',CONTENT_OS_LITE_MCP:'off'}));
const queues=['main','email','email-bulk','linkedin','youtube','x','future'];
const now=100000;const blank=id=>({id,pending:0,running:0,retry:0,uncertain:0,refresh:0,scheduled:0,connected:false,ready:true});
const snapshot={complete:true,includesDurableTimers:true,includesRefresh:true,includesUncertain:true,observedAt:now,queues:queues.map(blank)};
const make=(s=snapshot,memoryMiB=600)=>planWorkers({queues,snapshot:s,now,memoryMiB});
const p=make();assert.deepEqual(p.required,queues.slice(0,3));assert.deepEqual(p.idleCandidates,queues.slice(3));assert(p.lowMemory);assert(!p.applyEnabled);
for(const flag of ['complete','includesDurableTimers','includesRefresh','includesUncertain'])assert.deepEqual(make({...snapshot,[flag]:false}).required,queues);
for(const observedAt of [now-30001,now+1,NaN])assert.deepEqual(make({...snapshot,observedAt}).required,queues);
assert.deepEqual(make({...snapshot,queues:snapshot.queues.slice(1)}).required,queues);
for(const key of ['pending','running','retry','uncertain','refresh','scheduled','connected']){
 const copy=structuredClone(snapshot);copy.queues[3][key]=key==='connected'?true:1;
 assert(make(copy).required.includes('linkedin'));
}
const unknown=structuredClone(snapshot);unknown.queues[4].pending=-1;assert.deepEqual(make(unknown).required,queues);
assert(!make(snapshot,5000).lowMemory);assert.equal(make().applyEnabled,false);
console.log('PASS: concurrent AI initialization, retry after failure, optional MCP default preservation, adaptive fail-open queue advisory and no automatic action.');
