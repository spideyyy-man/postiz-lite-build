# Postiz Lite V4 — deployment acceptance record

## Verified cloud evidence

All measurements are from disposable Linux runners, using the pinned Postiz image
`sha256:6284d27788b500b11fd406ee70a14dff2b1cf4828487c54f6313542c9402b396`.
They exclude Windows/WSL host overhead and do not measure production load.

| Run | Profile | Mean MiB | Last MiB | Last six mean MiB | Result |
|---|---|---:|---:|---:|---|
| 48977422419 | Baseline | 1176.63 | 1172.05 | 1169.51 | Pass |
| 48977435872 | 512 MiB Node heap | 1130.07 | 1121.21 | 1119.56 | Pass |
| 48978496084 | Baseline repeat | 1185.73 | 1173.61 | 1170.73 | Pass |
| 48978507088 | 512 MiB heap, disk-backed PG | 1067.01 | 1048.50 | 1047.54 | Pass |
| 48978737413 | Actual worker fixture, baseline | 1193.93 | 1190.57 | 1189.12 | Pass |

The 512 MiB disk-backed profile passed REST API, Nginx, orchestrator, all
36 queue/type observations, repeated health and owned-volume cleanup. The
actual Postiz `missingPostWorkflow` fixture separately passed with a completed
database-backed activity, durable timer and no publishing records.
Temporal workflow-record persistence across a Temporal restart was separately
verified by run 48967751929; it is not proof of complete Postiz worker recovery.

## Candidate comparison

Run 48979841649 compares 512 and 384 MiB old-space ceilings per Node process
with MALLOC_ARENA_MAX=2, disk-backed isolated PostgreSQL storage, 32 MiB
shared buffers and unchanged application/container limits. It includes the
actual worker fixture and post-fixture health in both variants.

Promotion criteria:
- Require both the chosen candidate's fresh schema and exact search attributes.
- Require direct and proxied backend readiness, orchestrator readiness, all
  36 poller observations, post-sample and post-fixture health.
- Require completion of the actual Postiz activity and durable timer with
  no publishing records, and verified isolated resource cleanup.
- Compare equal-duration samples, not merely the lowest point. Report mean,
  last six mean and sampled maximum separately; the 1024 MiB idle target
  requires sustained late-sample memory below 1024 MiB, not a hard cap.
- Prefer the less restrictive 512 MiB profile unless 384 MiB provides a
  useful measured advantage and passes the same checks. Neither is approved
  for production solely on the basis of these smoke tests.

## Local rollout gates (not yet executed)

- Synchronize the local snapshot without overwriting uncommitted work.
- Verify the pinned image, available Windows and Docker memory, free disk and
  absence of collisions with the existing stack. Do not bypass host preflight.
- Use fresh dedicated volumes and separate roles/databases; never run the
  benchmark against existing records or remove production volumes.
- Initialize and verify Prisma schema and Temporal SQL visibility attributes
  before enabling the launcher schema-ready gate. Skip demo search attributes
  only for the fresh lab; preserve organizationId and postId as Text.
- Keep every platform queue enabled, internal infrastructure unexposed,
  registration disabled, and the local API loopback-only.
- Measure real Windows/WSL memory, execute controlled workflow and recovery
  checks, then validate Content OS integration and authorized account onboarding.
- Dynamic worker lifecycle remains advisory-only. Do not enable automatic
  worker removal until scheduled-work coverage, backlog, and safe draining
  are verified. Real social publishing and OpenWA end-to-end remain unverified.

Cloud acceptance is not local deployment approval.
