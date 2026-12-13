# Commercial Reliability Upgrade Plan

## Scope and current evidence
- Basis: [commercial-readiness audit](file:///d:/Codex/ChoukaiManager/CodeReview/商用化差距审核结果.md) and the [authoritative PRD](file:///d:/Codex/ChoukaiManager/购物中心开业筹备期空间数字化管理平台_店铺区域MVP_产品开发文档_v1.0.md).
- Retain one project, **L1+B1 / 97 shops / four business layers**, Vue/FastAPI/PostgreSQL 15+, and single-server deployment. No floor expansion, CAD redesign, offline write queue, or microservices.
- Current code confirms destructive condition regeneration, non-atomic version checks, incomplete error parsing, unguarded detail requests, and unsafe import/rollback paths. Historical 70-test/build results are not new verification; PostgreSQL, devices, and deployment remain acceptance work.
- Preserve existing permissions except for the explicitly confirmed shop master-data restriction below; preserve field visibility, state rules, stable shop/SVG identifiers, and all current database/log changes. This plan does not authorize implementation or production changes.

## Target decisions
- **Confirmed by you:** claim editing ownership when editing starts. One shop is exclusive across all four layers; different shops remain independently editable.
- **Confirmed by you — administrator-only shop master data:** only the system administrator (`admin`) may change shop numbers (`space_code`, `leasing_code`), business area (`area_m2`), or business format (`business_format`). Business administrators (`business_admin`), patrol users, and viewers cannot change these fields through UI, direct API, import, batch, or rollback paths. Existing viewing permissions and authorized progress/measurement/rectification updates remain unchanged. Editing ownership never grants additional field permissions; administrators also remain subject to leases, version checks, and auditing.
- **Proposed implementation:** PostgreSQL-backed leases and atomic version checks, REST writes, authenticated SSE notifications, and a durable event outbox. Keep one API worker initially; do not add Redis or WebSockets.
- Frontend-only locks are rejected because missed notifications cannot protect data. SSE fits server-to-client notifications while retaining existing REST APIs.
- A lease is business editing ownership, not a database transaction held during editing and not an SVG resource.

## 1. Prevent data loss and cross-shop contamination
**Primary files:** [spaces.py](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/spaces.py), [conditions.py](file:///d:/Codex/ChoukaiManager/app/backend/app/conditions.py), [excelio.py](file:///d:/Codex/ChoukaiManager/app/backend/app/excelio.py), [client.js](file:///d:/Codex/ChoukaiManager/app/frontend/src/api/client.js), and affected [workspace components](file:///d:/Codex/ChoukaiManager/app/frontend/src/components/workspace).

- Enforce the administrator-only master-data rule in a shared backend permission check, retaining existing administrator-only shop update and code-change routes. Make protected fields read-only for nonadministrators without changing field visibility; do not rely on hidden controls. Unauthorized direct mutation requests return `403` before any business changes. Add role-specific regression coverage in the backend API tests and frontend editor tests; reuse [security.py](file:///d:/Codex/ChoukaiManager/app/backend/app/security.py) rather than introducing a new role system. Complete import and batch enforcement in phase 4.
- Replace delete/recreate with a shared condition merge keyed by condition identifier. Identical format/area values make no changes. Real changes retain row IDs, measurements, notes, custom dates, and custom conditions; update calculated standards, recompute readiness, audit consequential changes, and deactivate obsolete standard conditions. Unsigned recommendations remain nonrequired.
- Standardize backend error envelopes; temporarily accept both top-level and nested `detail` responses in the client. Preserve conflict details and validation errors.
- Guard asynchronous responses in timeline, conditions, punchlist, matrix, and history. Capture immutable shop/layer/record identity when opening an editor; invalidate it on navigation so an old form cannot save into another shop.
- Distinguish template placeholders from persisted nodes. Authorized managers create a missing node with its complete permitted payload in one transaction; existing nodes use versioned updates. Patrol permissions do not expand, and GET requests never create records.
- Reject invalid-date import rows before queuing; populate required issue fields before insertion. Keep rollback unavailable until the safe implementation in phase 4 passes.

**Completion:** automated regressions prove rename preserves all progress, genuine standard changes preserve facts, delayed requests never cross shops, conflicts are actionable, and no-demo/new-shop setup supports valid editing. Each nonadministrator role is unable to change protected master fields through UI or direct API; rejected requests leave business data unchanged. Authorized operational updates still work, while administrator master-data changes are audited and preserve engineering progress.

## 2. Introduce migrations and server-enforced ownership
**Depends on:** phase 1 business semantics.

**Primary files:** [models.py](file:///d:/Codex/ChoukaiManager/app/backend/app/models.py), [common.py](file:///d:/Codex/ChoukaiManager/app/backend/app/common.py), [business routers](file:///d:/Codex/ChoukaiManager/app/backend/app/routers), [seed.py](file:///d:/Codex/ChoukaiManager/app/backend/seed/seed.py). Add focused migration, lease, and mutation-service modules.

- Add Alembic baseline and additive migrations for leases, aggregate shop revisions, outbox events, and task-recovery metadata. Run migration before seeding; baseline-stamp existing databases only after schema validation. Test upgrades on copies without resetting data or UIDs.
- Lease key: project + shop; ownership: authenticated user + browser-tab edit session + opaque token + increasing fencing generation. Proposed defaults: **60-second expiry, 20-second renewal**, database clock. Provide acquire/renew/release/status APIs.
- Every mutation validates ownership and serializes against lease reclamation inside its transaction. Use atomic conditional versioned updates/deletes; reject stale versions or leases with machine-readable 409 errors. A stale editor cannot write after another editor acquires ownership.
- Cover manual edits, creation/deletion, code changes, archival, imports, rollback, and matrix sign-off—including dependent condition changes. Reserve multiple shops in deterministic order; global matrix changes acquire all affected resources or fail without side effects. New-shop allocation and shared configuration use appropriate project/record coordination.
- Commit related business changes, complete audit records, revisions, event records, and successful-save lease release together. Multi-record saves use one explicit command, not several independently committed requests.

**Completion:** real concurrent PostgreSQL connections demonstrate exactly one winner, rejected stale writers, independent-shop progress, safe create uniqueness, and rollback of both data and audit on failure. Missing notifications cannot bypass enforcement.

## 3. Connect editing UX and reliable synchronization
**Depends on:** phase 2.

**Primary files:** [map store](file:///d:/Codex/ChoukaiManager/app/frontend/src/stores/map.js), workspace editors, [WorkspaceView.vue](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/WorkspaceView.vue), [mapstate.py](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/mapstate.py), [main.py](file:///d:/Codex/ChoukaiManager/app/backend/app/main.py), [nginx.conf](file:///d:/Codex/ChoukaiManager/app/frontend/nginx.conf). Add collaboration store and event-stream service.

- Viewing remains lock-free. Entering an editor first acquires ownership and current data. Other employees see the owner and read-only state; a second tab competes normally.
- Save releases ownership atomically; cancel/navigation releases best-effort. Validation errors retain a valid lease. Disconnect or expiry disables submission and preserves the draft; reconnect requires ownership/data revalidation and explicit reconciliation. Never silently replay stale edits.
- Publish lease and committed-data events through authenticated fetch-based SSE, using the existing authorization header. Do not expose tokens or confidential field values. Start after authentication/password-change gating; close on logout/unmount.
- Store events for seven days with replay-safe committed ordering; never assume sequence allocation equals commit order. Provide snapshot-plus-cursor resynchronization, duplicate handling, and full refresh for expired cursors. Notifications do not wait for every browser acknowledgment.
- Use a database-authoritative data revision for cache validity. Refresh affected details, lists, colors, summaries, and matrices; retain selection, filters, zoom, and SVG DOM ownership. Disable proxy buffering and add stream heartbeats.

**Completion:** multi-browser tests show automatic convergence, including reconnect and missed/duplicate events. Closed or suspended clients cannot cause permanent locks; expired ownership is reclaimable without accepting old writes.

## 4. Make imports and rollback recoverable
**Depends on:** phases 1–2; can proceed alongside phase 3.

**Primary files:** [imports.py](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/imports.py), [excelio.py](file:///d:/Codex/ChoukaiManager/app/backend/app/excelio.py), [audit.py](file:///d:/Codex/ChoukaiManager/app/backend/app/audit.py), [ImportExportView.vue](file:///d:/Codex/ChoukaiManager/app/frontend/src/views/ImportExportView.vue).

- Preserve two-stage import, row-error reporting, valid-row processing, empty-cell preservation, and missing-row nondeletion. Exclude busy shops as complete shop groups with explicit errors; never split dependent changes. Global matrix changes remain all-or-nothing.
- Close the current Excel business-format permission loophole. At precheck, reject each nonadministrator row attempting a protected master-data change with an explicit field/permission error; otherwise valid rows may proceed. Unchanged protected values are context only and must not become assignments during execution. `space_code` remains a permitted shop lookup key, not a renumbering operation; this requirement does not add area or renumbering columns to the existing template.
- Recheck the submitting user's current account/role at confirmation and actual execution, including queued or retried work. The worker and an administrator confirming another user's batch must not silently elevate the submitter's permissions. Apply the same master-data permission policy to batch mutations; retain administrator-only rollback.
- Persist queued/running/done/failed/interrupted/rolled-back states. Replace background-task-only execution with a supervised database-backed dispatcher, fenced claims, heartbeat, atomic confirmation, and idempotency.
- Commit accepted business rows, audits, events, and completion state together. Unexpected execution failures roll back the business transaction. Lost workers become interrupted after fencing/expiry; retries require fresh precheck/reconfirmation. Already committed work is not repeated.
- Audit every cascade and resulting version. Before rollback, validate all touched records and expected created/absent records. Any subsequent change rejects the entire rollback. Restore typed dates and advance versions monotonically; never force-overwrite or silently delete later work.

**Completion:** duplicate confirmation, process termination, invalid dates, concurrent edits, and rollback after later modifications produce correct terminal states without duplicate effects, partial business commits, or overwritten work. A business administrator's imported format change produces a row-level permission error and no master-data change; valid operational rows still import. Tests cover role revocation between precheck, confirmation, and execution, unchanged protected context, and administrator imports that remain audited and preserve progress.

## 5. Prove deployment, performance, and recovery
**Depends on:** phases 1–4.

**Primary files:** [Compose](file:///d:/Codex/ChoukaiManager/docker-compose.yml), [entrypoint](file:///d:/Codex/ChoukaiManager/app/backend/docker-entrypoint.sh), [health routes](file:///d:/Codex/ChoukaiManager/app/backend/app/routers/meta.py), seed/configuration, [test fixtures](file:///d:/Codex/ChoukaiManager/app/backend/tests/conftest.py), [frontend package](file:///d:/Codex/ChoukaiManager/app/frontend/package.json), and [deployment runbook](file:///d:/Codex/ChoukaiManager/deploy/README.md).

- Production defaults disable demo business data and fabricated opening/milestone dates. Require validated business configuration. Separate liveness/readiness; readiness checks database, migration version, and release SVG/UID consistency. Startup failures must not report ready.
- Add isolated PostgreSQL tests alongside SQLite, Vitest/Vue Test Utils, Playwright multi-context E2E, and Locust load scenarios. Existing fixtures must not override PostgreSQL tests with SQLite or target a real business database. Run regression tests before and after each repair; CI covers tests, builds, migration upgrades, and SVG release gates.
- Acceptance: **50 simultaneous users; initial display and committed-update-to-redraw P95 ≤3 seconds**, measured end-to-end in browsers on the real-scale and 2× datasets—not only HTTP timings.
- Test desktop, phone, and tablet on company Wi-Fi, including cold startup, suspend, disconnect, restart, reconnect, and editing collisions.
- Automate daily off-host backups; retain **at least 30 backup sets**, demonstrate **RPO ≤24 hours / RTO ≤4 hours** in a clean restore drill. Monitor readiness, errors, slow requests, disk/database capacity, stale jobs, and event backlog; route alerts to an assigned operator.
- Rehearse compatible application/schema rollback on restored copies. Preserve new production writes; do not blindly restore an old backup over ongoing work.

**Completion:** reproducible test, performance, deployment, alert, migration, and restore evidence passes. Missing company-server/device access blocks acceptance rather than being counted as success.

## 6. Complete business handover
**Depends on:** technical acceptance.

- Reconcile **97/97 shops**, confirm real dates and business data, close the two flagged B1 mappings, and obtain signed business-format/plan-date coverage thresholds.
- Run alongside the existing spreadsheet for **two consecutive weekly reconciliation cycles**. Only then switch the authoritative source.
- Business supplies dates/thresholds and acceptance ownership; IT supplies the target host, network access, backup destination, and alert recipient before deployment qualification.
- The audit excluded comprehensive security review. The confirmed administrator-only shop master-data rule is explicitly in scope; it does not expand this plan into a full security redesign. Preserve other protections and require a separate security/IT release decision before actual production approval.

## Overall completion marker
All audit blockers have passing regression evidence; nonadministrators cannot change protected shop master data through any application write path; simultaneous writes cannot lose or misdirect data; ownership recovers after failures; clients synchronize; imports and rollback preserve subsequent work; performance, recovery, and two-cycle business reconciliation pass. No fixed delivery date is promised before implementation sizing and infrastructure availability are confirmed.