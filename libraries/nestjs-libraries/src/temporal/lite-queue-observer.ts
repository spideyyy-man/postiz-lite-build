// Read-only diagnostic: recent pollers are not proof of worker readiness,
// backlog absence, or durable scheduled-work coverage.
type Kind = 'activity' | 'workflow';
type Probe = (id: string, kind: Kind) => Promise<number | null>;
type Observation = { id: string; kind: Kind; pollers: number | null; state: 'observed' | 'no-pollers' | 'unknown' };
type Report = { status: 'observed' | 'partial'; observedAt: number; observations: Observation[]; complete: false; applyEnabled: false };
type Inspect = (probe: Probe) => Promise<Report>;
export function createQueueObserver(clock = Date.now) {
  let pending: Promise<Report> | undefined;
  let cached: { key: string; report: Report } | undefined;
  return async (queues: string[], connect: (inspect: Inspect) => Promise<Report>): Promise<Report> => {
    if (!Array.isArray(queues) || queues.length > 128 || !queues.includes('main') ||
        queues.some(q => typeof q !== 'string' || !q.length || q.length > 128)) throw Error('Invalid registry');
    const unique = [...new Set(queues)].sort();
    const key = JSON.stringify(unique);
    if (cached?.key === key && clock() >= cached.report.observedAt && clock() - cached.report.observedAt < 30000) return cached.report;
    if (pending) return pending;
    pending = (async () => {
      const requests: {id: string; kind: Kind}[] = [
        {id:'main',kind:'workflow'},
        ...unique.map(id => ({id,kind:'activity' as const})),
      ];
      const observations: Observation[] = [];
      const began = clock();
      try {
        await connect(async probe => {
          // Sequential batches of four, short per-RPC deadline in adapter.
          // Stop submitting new requests after the observation budget.
          for (let i=0; i<requests.length; i+=4) {
            const batch=requests.slice(i,i+4);
            const rows=await Promise.all(batch.map(async r => {
              let count: number | null = null;
              if (clock()-began < 12000) {
                try { const n=await probe(r.id,r.kind); if (typeof n==='number' && Number.isSafeInteger(n) && n>=0) count=n; } catch {}
              }
              return {...r,pollers:count,state:count===null?'unknown':count===0?'no-pollers':'observed'} as Observation;
            }));
            observations.push(...rows);
          }
          return {status:'partial',observedAt:clock(),observations,complete:false,applyEnabled:false};
        });
      } catch {}
      for (const r of requests) {
        if (!observations.some(x => x.id===r.id && x.kind===r.kind))
          observations.push({...r,pollers:null,state:'unknown'});
      }
      const report: Report={status:observations.every(x=>x.state==='observed')?'observed':'partial',observedAt:clock(),observations,complete:false,applyEnabled:false};
      cached={key,report};
      return report;
    })();
    try { return await pending; } finally { pending=undefined; }
  };
}
