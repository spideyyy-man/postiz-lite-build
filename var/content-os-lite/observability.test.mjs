import assert from 'node:assert/strict';
import {createQueueObserver} from '../../libraries/nestjs-libraries/src/temporal/lite-queue-observer.ts';
import {assessResources} from './resource-advice.mjs';
const queues=['main','email','email-bulk','linkedin','youtube','x'];
let now=100000,connects=0,calls=0,active=0,maxActive=0;
const observer=createQueueObserver(()=>now);
const connect=async inspect=>{connects++;return inspect(async(id,kind)=>{calls++;active++;maxActive=Math.max(active,maxActive);await Promise.resolve();active--;if(id==='youtube')throw Error('fixture');return id==='x'?0:2;})};
const [a,b]=await Promise.all([observer(queues,connect),observer(queues,connect)]);
assert.equal(connects,1);assert.equal(calls,queues.length+1);assert(maxActive<=4);assert.deepEqual(a,b);
assert.equal(a.complete,false);assert.equal(a.applyEnabled,false);assert.equal(a.status,'partial');
assert(a.observations.some(x=>x.id==='main'&&x.kind==='workflow'));
assert.equal(a.observations.find(x=>x.id==='youtube').state,'unknown');
assert.equal(a.observations.find(x=>x.id==='x').state,'no-pollers');
await observer(queues,connect);assert.equal(connects,1);
now+=31000;await observer(queues,connect);assert.equal(connects,2);
const down=await createQueueObserver()(queues,async()=>{throw Error('down')});
assert(down.observations.every(x=>x.state==='unknown'));assert.equal(down.complete,false);
const ready=await createQueueObserver()(queues,inspect=>inspect(async()=>1));
assert.equal(ready.status,'observed');assert.equal(ready.complete,false);
await assert.rejects(observer(['x'],connect));
for(const sample of [{freeMiB:416,totalMiB:8192,queuedWork:0},{freeMiB:5000,totalMiB:8192,queuedWork:1},{freeMiB:5000,totalMiB:8192},{freeMiB:NaN,totalMiB:8192,queuedWork:0}]){
 const r=assessResources(sample);assert.equal(r.allowHeavyBuild,false);assert.equal(r.allowWorkerShutdown,false);assert.equal(r.automaticAction,false);
}
assert(assessResources({freeMiB:5000,totalMiB:8192,queuedWork:0}).allowHeavyBuild);
console.log('PASS: queue poller observations, failure/unknown states, 4-way RPC bound, cache/single-flight, no shutdown authority, conservative resource gate.');
