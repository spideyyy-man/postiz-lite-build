// Opt-in single-instance profile. Keep main and email workers available.
// Only for new isolated installations until all existing workflows are audited.
type Env = Record<string, string | undefined>;
export function createLiteWorkerProfile(env: Env, available: string[], email: string[], excluded: string[]) {
  if (env.CONTENT_OS_LITE !== 'true') return undefined;
  // The default Lite deployment retains every upstream platform queue.
  // An explicit subset is reserved for separate, single-purpose lab deployments.
  const raw = (env.CONTENT_OS_LITE_QUEUES || 'all').trim();
  const selected = raw === 'all' ? [...new Set(available)] : raw.split(',').map(x => x.trim()).filter(Boolean);
  if (!selected.length) throw new Error('Lite requires an explicit provider queue allowlist');
  const invalid = selected.filter(x => !available.includes(x));
  if (invalid.length) throw new Error('Unknown Lite queue: ' + invalid.join(','));
  const keep = new Set(['main', ...email, ...selected]);
  if (excluded.some(x => keep.has(x))) throw new Error('EXCLUDE_QUEUE conflicts with Lite required queues');
  const cap = Number(env.CONTENT_OS_LITE_ACTIVITY_CAP || '4');
  if (!Number.isSafeInteger(cap) || cap < 1 || cap > 64) throw new Error('Lite activity cap must be 1-64');
  return { accepts: (q: string) => keep.has(q), activityCap: cap, queues: [...keep] };
}
