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

## Completed candidate comparison

Run 48979841649 passed both variants, with the same actual Postiz maintenance
fixture, all 36 queue/type observations, post-fixture health and volume cleanup.

| Profile | Mean MiB | Last six mean MiB | Last MiB | Maximum sampled MiB | Application cgroup peak MiB |
|---|---:|---:|---:|---:|---:|
| 512 MiB heap, disk PG | 1063.48 | 1047.09 | 1048.77 | 1219.16 | 1010.79 |
| 384 MiB heap, disk PG | 1020.41 | 1021.51 | 1023.51 | 1059.87 | 868.76 |

The 384 MiB candidate meets the defined late-sample mean target of 1024 MiB
in this short cloud test, not a continuous or production memory ceiling.
Its post-fixture sample is approximately 1037.62 MiB; the sampled maximum
also exceeded the target. The heap cap is per Node process, not total RAM.
Compared with baseline run 48978496084, mean RAM is 13.94% lower.
Candidate selection: 384 MiB is the lower-memory candidate for further
validation; 512 MiB remains the conservative comparison and fallback.
No production profile has been approved.

## Recovery evidence

Run 48980343185 passed actual application restart on the baseline:
- Pending maintenance workflow history and run identity preserved.
- Fresh database-backed activity and durable timer executed after restart.
- Backend, proxy and 36 queue/type checks passed after restart.
- Application restart readiness: 11.79 seconds.
- No publishing records were created; cleanup passed.

Run 48982854706 passed both optimized profiles, including all 36 queue/type
observations, real worker activity, preserved pending history, fresh activity
after restart and isolated volume cleanup.

| Profile | Mean MiB | Late mean MiB | Sample max MiB | Restart readiness |
|---|---:|---:|---:|---:|
| 384 MiB | 1025.60 | 1025.82 | 1071.01 | 12.57 s |
| 512 MiB | 1050.70 | 1048.44 | 1135.52 | 12.16 s |

The 384 MiB profile remains the lower-memory candidate, but the repeated
late mean exceeded the 1024 MiB target by 1.82 MiB. Do not claim consistent
sub-1 GiB memory or production approval. Timer expiration, production
publishing, high-load stability and local host overhead remain unverified.
The 512 MiB profile is the conservative fallback. Local deployment stays
gated; routine development and synthetic tests run in GitHub Actions.

## Actual Content OS connector acceptance

Run 49009891810 (job 150746221994) passed on the 384 MiB disk-backed profile.
The exact Auto-Post module at commit 698672e946880c750577cb2dfb9636fe2bd051e9
was copied into the disposable app container. SHA-256:
d820f662fd2dbab469c08f77ba01e1881df0bce2de7cc6d6ce17facd2a7544c1.

- Valid API key returned the expected disabled synthetic channel.
- Missing and invalid keys were rejected; the other organization's channel
  was not returned.
- The connector retained publishing=false. No external credentials or posts.
- All 36 queue/type observations, actual worker recovery, fixture and
  container/volume cleanup passed.
- Mean RAM 1021.05 MiB; last six mean 1022.98 MiB; last sample 1024.66 MiB;
  maximum sampled 1058.27 MiB. Restart readiness 12.56 seconds.
- The earlier repeated test exceeded 1 GiB, so this remains approximately
  a 1 GiB idle candidate, not a hard memory guarantee.

Cross-repository runs in Auto-Post failed to retrieve the pinned GHCR image
(manifest unknown). The passing test ran in the image-owning repository
without modifying registry permissions. This is actual application-to-
connector HTTP compatibility, not live social account or publishing proof.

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
