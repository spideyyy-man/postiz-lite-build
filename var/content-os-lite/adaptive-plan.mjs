// Advisory only. Never starts/stops workers or queries credentials.
// Snapshot producer must eventually prove complete durable-work coverage,
// including timers, token refresh, retries, uncertain delivery and activities.
export function planWorkers({queues,snapshot,now=Date.now(),memoryMiB,minimumMiB=4096}={}){
 if(!Array.isArray(queues)||!queues.length||queues.some(q=>typeof q!=='string'||!q.trim())||new Set(queues).size!==queues.length)throw Error('Invalid upstream queue registry');
 if(!['main','email','email-bulk'].every(q=>queues.includes(q)))throw Error('Required queue missing');
 if(!Number.isFinite(now)||!Number.isFinite(minimumMiB)||minimumMiB<0)throw Error('Invalid planning parameters');
 const lowMemory=!Number.isFinite(memoryMiB)||memoryMiB<minimumMiB;
 const all=reason=>({mode:'retain-all',required:[...queues],idleCandidates:[],reason,lowMemory,applyEnabled:false});
 if(!snapshot||snapshot.complete!==true||snapshot.includesDurableTimers!==true||snapshot.includesRefresh!==true||snapshot.includesUncertain!==true||!Number.isFinite(snapshot.observedAt)||snapshot.observedAt>now||now-snapshot.observedAt>30000||!Array.isArray(snapshot.queues))return all('Snapshot missing, stale or incomplete');
 if(snapshot.queues.length!==queues.length||new Set(snapshot.queues.map(q=>q?.id)).size!==queues.length)return all('Queue coverage incomplete');
 const byId=new Map(snapshot.queues.map(q=>[q?.id,q]));
 const required=[],idleCandidates=[];
 for(const id of queues){
  const q=byId.get(id);
  if(!q||!['pending','running','retry','uncertain','refresh','scheduled'].every(k=>Number.isSafeInteger(q[k])&&q[k]>=0)||typeof q.connected!=='boolean'||typeof q.ready!=='boolean')return all('Queue state unknown');
  if(['main','email','email-bulk'].includes(id)||q.connected||!q.ready||['pending','running','retry','uncertain','refresh','scheduled'].some(k=>q[k]>0))required.push(id);
  else idleCandidates.push(id);
 }
 return {mode:'advisory',required,idleCandidates,lowMemory,reason:'Candidates only; live shutdown needs verified runtime lifecycle and durable-work monitoring.',applyEnabled:false};
}
