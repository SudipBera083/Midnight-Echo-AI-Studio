# Human Authorization Certification & Negative Bypass Matrix (Phase E.7.64)

**Release Lifecycle:**
`DRAFT` -> `APPROVED` -> `PUBLISH_AUTHORIZED` -> `PENDING_CONFIRMATION` -> `QUEUED` -> `UPLOADING` -> `PROCESSING` -> `PUBLISHED` (real) / `SIMULATED_COMPLETE` (simulation)

---

## Mandatory Authorization Gates

1. **Release Approval (`APPROVED`):** Explicit operator approval recorded (`approved_by`, `approved_at`). Does **not** authorize publishing or create a `PublishingJob`.
2. **Publish Authorization (`PUBLISH_AUTHORIZED`):** Explicit authorization (`published_authorized_by`, `published_authorized_at`). Does **not** prepare or start a `PublishingJob`.
3. **Publishing Console Preparation (`PENDING_CONFIRMATION`):** Backend preflight validates assets, metadata, AI disclosure, channel ownership, and idempotency key; creates `PublishingJob` in `PENDING_CONFIRMATION` without enqueuing Celery upload tasks.
4. **Final Human Confirmation (`QUEUED`):** Authenticated, CSRF-protected operator with project/channel ownership submits explicit confirmation (`final_confirmation_operator`, `final_confirmed_at`, immutable `confirmation_snapshot`). Only then does the backend transition to `QUEUED` and enqueue `studio.publish_initiate`.
5. **Execution-Time Revalidation (`publish_initiate_task`):** Inside `transaction.atomic()` with `select_for_update(of=("self",))`, Celery revalidates `final_confirmation_operator`, `final_confirmed_at`, `confirmation_snapshot` identity match, release status, channel validity, and non-cancelled state before touching any provider.

---

## Negative Bypass Test Matrix

| Bypass Attempt | Enforced Control | Verified Outcome | Automated Test |
|---|---|---|---|
| `QUEUED` job without `final_confirmation_operator` / `final_confirmed_at` / `confirmation_snapshot` | `publish_initiate_task` execution-time revalidation | Transitions to `FAILED` with confirmation error; provider never called | `test_human_authorization_bypass_negative_matrix` |
| Unapproved release (`DRAFT`) sent to prepare/confirm | `run_publish_preflight` & console views | Rejected with `400` preflight failure | E.7.56 / E.7.60 suites |
| Cancelled job restarted (`CANCELLED` -> `QUEUED`) | `ALLOWED_JOB_TRANSITIONS` in `publishing_lifecycle.py` | Raises `InvalidPublishingTransitionError` | `test_human_authorization_bypass_negative_matrix` |
| Non-owner / unauthorized user calls `confirm/` | DRF permission + `project.owner` / `channel.owner` check | Rejected with `403` / `404` | `test_human_authorization_bypass_negative_matrix` |
| Duplicate confirmation request on same job | Transactional `select_for_update` + idempotency key | Returns `already_confirmed=True`; no duplicate Celery task | E.7.56 / E.7.57 suites |
| Mutating release metadata after confirmation | `confirmation_snapshot` immutability | Provider uses `confirmation_snapshot`, not mutable post-confirm edits | E.7.56 / E.7.61 suites |
