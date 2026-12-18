# Celery Reconciliation Scheduling Audit (Phase E.7.64)

**Task:** `studio.publish_reconcile` (`core/studio/publishing_tasks.py`)  
**Beat Entry:** `CELERY_BEAT_SCHEDULE['periodic-publishing-reconcile']` (`core/config/settings.py`)

---

## Configuration & Concurrency Controls

- **Schedule Interval:** `300.0` seconds default (`PUBLISHING_RECONCILE_INTERVAL_SECONDS=300`), conservative to avoid API quota pressure and worker contention.
- **Overlap Prevention:** `publish_reconcile_task` acquires a distributed cache lock (`midnight_echo:lock:publish:reconcile_sweep`, default TTL `240`s) when `job_id is None`. Duplicate/overlapping Beat runs return `{"reconciled_count": 0, "results": [], "skipped": "lock_held"}`.
- **Row-Level Locking:** Each candidate job is locked inside `transaction.atomic()` using `PublishingJob.objects.select_for_update().get(pk=j.pk)`.
- **Target States:** Sweeps only `UPLOADING`, `UPLOAD_PAUSED`, and `PUBLICATION_UNKNOWN` older than `YOUTUBE_UPLOAD_STALE_SECONDS` (default `300`s), capped at `50` jobs per sweep.

## Safety & Mode Rules

| Scenario | Behavior | Verified |
|---|---|---|
| No pending jobs | Returns `reconciled_count: 0`, no DB writes | `test_reconcile_sweep_no_pending_jobs_and_overlap_lock` |
| Overlapping Beat execution | Cache lock held -> returns `skipped: lock_held` | `test_reconcile_sweep_no_pending_jobs_and_overlap_lock` |
| Terminal jobs (`PUBLISHED`, `SIMULATED_COMPLETE`, `CANCELLED`, `FAILED`) | Skipped (`skipped_terminal`), never retried | `test_reconcile_skips_simulated_complete_and_preserves_unknown` |
| `PUBLICATION_UNKNOWN` with full offset | Preserved as `PUBLICATION_UNKNOWN` (`unknown_requires_evidence`); never promoted to `PUBLISHED` or `SIMULATED_COMPLETE` | `test_reconcile_skips_simulated_complete_and_preserves_unknown` |
| Interrupted `UPLOADING` simulation job | Reconciles authoritative `provider_offset` and pauses (`UPLOAD_PAUSED`) | `test_reconcile_expired_session_and_interrupted_upload` |
| Expired upload session | Pauses (`UPLOAD_PAUSED`) for safe re-initiation if retries remain, else `FAILED` | `test_reconcile_expired_session_and_interrupted_upload` |
| `YOUTUBE_PUBLISHING_ENABLED = False` on real job | Skips external provider call (`skipped_publishing_disabled`) while preserving offsets & evidence | `test_emergency_shutdown_blocks_real_initiation_and_preserves_state` |
| No channel connected | No active jobs -> zero external calls | `test_reconcile_sweep_no_pending_jobs_and_overlap_lock` |

**Result:** `studio.publish_reconcile` is safe for periodic Celery Beat execution in both simulation and future real-provider modes.
