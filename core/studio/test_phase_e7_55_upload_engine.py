from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import tempfile
import threading

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from ai_providers.youtube_upload_provider import (
    UploadErrorClassification,
    UploadProviderError,
    get_upload_provider,
)
from studio.models import (
    LyricsVersion,
    MusicGeneration,
    ProductionProject,
    PublishingJob,
    PublishingJobStatus,
    ReleasePackageStatus,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    YouTubeChannelConnection,
    YouTubeChannelStatus,
    YouTubeReleasePackage,
    YouTubeVideo,
)
from studio.publishing_lifecycle import (
    InvalidPublishingTransitionError,
    build_publishing_idempotency_key,
    create_or_get_publishing_job,
    run_publish_preflight,
    transition_publishing_job,
)
from studio.publishing_tasks import (
    publish_initiate_task,
    publish_preflight_task,
    publish_reconcile_task,
    publish_upload_chunks_task,
    publish_verify_processing_task,
    publish_verify_publication_task,
)


@override_settings(CELERY_TASK_ALWAYS_EAGER=True, YOUTUBE_PUBLISHING_ENABLED=False, YOUTUBE_UPLOAD_PROVIDER="simulation")
class UploadEnginePhaseE755Tests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

        self.operator = User.objects.create_user(username="op_55", password="pw")
        op_group, _ = Group.objects.get_or_create(name="Studio Operator")
        self.operator.groups.add(op_group)

        self.owner = User.objects.create_user(username="owner_55", password="pw")
        self.other_user = User.objects.create_user(username="other_55", password="pw")

        self.project = ProductionProject.objects.create(
            title="Phase E7.55 Test Track",
            owner=self.owner,
        )

        # Create generated local video fixture (~120 KB)
        self.video_path = Path(self.tmpdir.name) / "master_v4.mp4"
        self.video_path.write_bytes(b"SIMVIDEO" * 15000)

        # Create valid 1280x720 thumbnail fixture
        self.thumb_path = Path(self.tmpdir.name) / "thumb.jpg"
        Image.new("RGB", (1280, 720), color=(20, 30, 60)).save(self.thumb_path)

        self.lyrics = LyricsVersion.objects.create(
            project=self.project,
            version_number=1,
            language="English",
            content="Echoes of Dawn",
            is_approved=True,
        )
        self.music_gen = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
        )
        self.storyboard = VideoStoryboard.objects.create(
            project=self.project, music_generation=self.music_gen
        )
        self.vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.storyboard,
            output_file_path=str(self.video_path),
            is_approved=True,
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            file_path=str(self.thumb_path),
            validation_passed=True,
        )
        self.channel = YouTubeChannelConnection.objects.create(
            owner=self.owner,
            channel_id="UC_E755_CHANNEL",
            channel_title="Midnight Echo Test Channel",
            encrypted_access_token="SECRET_ACCESS_TOKEN_SHOULD_NEVER_LEAK",
            encrypted_refresh_token="SECRET_REFRESH_TOKEN_SHOULD_NEVER_LEAK",
            status=YouTubeChannelStatus.CONNECTED,
        )
        self.pkg = YouTubeReleasePackage.objects.create(
            project=self.project,
            video_generation=self.vg,
            video_master_path=str(self.video_path),
            video_master_metrics={"duration_seconds": 180.0},
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            version_number=1,
            youtube_title="Echoes of Dawn — Official Release",
            description="Ambient meditative instrumental release.",
            tags=["ambient", "meditation"],
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="op_55",
            published_authorized_by="op_55",
        )

    def test_provider_safety_blocks_real_provider_without_fallback(self):
        sim = get_upload_provider("simulation")
        self.assertTrue(sim.is_simulated)
        with self.assertRaises(UploadProviderError) as ctx:
            get_upload_provider("youtube_v3")
        self.assertEqual(ctx.exception.classification, UploadErrorClassification.NON_RETRYABLE)

    def test_preflight_validation_cases(self):
        # Valid case
        ok = run_publish_preflight(release_pkg=self.pkg, channel_conn=self.channel, user=self.owner)
        self.assertTrue(ok["passed"], ok["errors"])
        self.assertEqual(PublishingJob.objects.count(), 0)

        # Missing approval
        self.pkg.approved_by = ""
        self.pkg.save(update_fields=["approved_by"])
        res = run_publish_preflight(release_pkg=self.pkg, channel_conn=self.channel, user=self.owner)
        self.assertFalse(res["passed"])
        self.assertTrue(any("approved" in e.lower() for e in res["errors"]))
        self.pkg.approved_by = "op_55"
        self.pkg.save(update_fields=["approved_by"])

        # Missing authorization
        self.pkg.status = ReleasePackageStatus.APPROVED
        self.pkg.save(update_fields=["status"])
        res = run_publish_preflight(release_pkg=self.pkg, channel_conn=self.channel, user=self.owner)
        self.assertFalse(res["passed"])
        self.pkg.status = ReleasePackageStatus.PUBLISH_AUTHORIZED
        self.pkg.save(update_fields=["status"])

        # Missing video master
        self.pkg.video_master_path = str(Path(self.tmpdir.name) / "nonexistent.mp4")
        self.pkg.save(update_fields=["video_master_path"])
        res = run_publish_preflight(release_pkg=self.pkg, channel_conn=self.channel, user=self.owner)
        self.assertFalse(res["passed"])
        self.pkg.video_master_path = str(self.video_path)
        self.pkg.save(update_fields=["video_master_path"])

        # Invalid thumbnail
        self.thumb.validation_passed = False
        self.thumb.save(update_fields=["validation_passed"])
        res = run_publish_preflight(release_pkg=self.pkg, channel_conn=self.channel, user=self.owner)
        self.assertFalse(res["passed"])
        self.thumb.validation_passed = True
        self.thumb.save(update_fields=["validation_passed"])

        # Invalid metadata
        self.pkg.youtube_title = ""
        self.pkg.save(update_fields=["youtube_title"])
        res = run_publish_preflight(release_pkg=self.pkg, channel_conn=self.channel, user=self.owner)
        self.assertFalse(res["passed"])
        self.pkg.youtube_title = "Echoes of Dawn — Official Release"
        self.pkg.save(update_fields=["youtube_title"])

        # Invalid channel connection
        self.channel.status = YouTubeChannelStatus.DISCONNECTED
        self.channel.save(update_fields=["status"])
        res = run_publish_preflight(release_pkg=self.pkg, channel_conn=self.channel, user=self.owner)
        self.assertFalse(res["passed"])
        self.channel.status = YouTubeChannelStatus.CONNECTED
        self.channel.save(update_fields=["status"])

        # Wrong owner
        res = run_publish_preflight(release_pkg=self.pkg, channel_conn=self.channel, user=self.other_user)
        self.assertFalse(res["passed"])
        self.assertTrue(any("owner" in e.lower() for e in res["errors"]))

    def test_idempotency_and_concurrent_job_creation(self):
        k1 = build_publishing_idempotency_key(
            release_package_id=self.pkg.pk,
            version_number=1,
            video_master_identity=str(self.video_path),
            channel_connection_id=self.channel.pk,
        )
        k2 = build_publishing_idempotency_key(
            release_package_id=self.pkg.pk,
            version_number=2,
            video_master_identity=str(self.video_path),
            channel_connection_id=self.channel.pk,
        )
        self.assertNotEqual(k1, k2)

        job1, created1 = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
        )
        job2, created2 = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
        )
        self.assertTrue(created1)
        self.assertFalse(created2)
        self.assertEqual(job1.pk, job2.pk)
        self.assertEqual(PublishingJob.objects.count(), 1)

        # Concurrent threads creating the same job
        results = []
        errors = []

        def _worker():
            try:
                j, _ = create_or_get_publishing_job(
                    release_pkg=self.pkg,
                    channel_conn=self.channel,
                    initiating_operator="owner_55",
                )
                results.append(j.pk)
            except Exception as exc:
                errors.append(str(exc))

        threads = [threading.Thread(target=_worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertTrue(all(jid == job1.pk for jid in results))
        self.assertEqual(PublishingJob.objects.count(), 1)

    def test_invalid_lifecycle_transitions_rejected(self):
        job, _ = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
        )
        with self.assertRaises(InvalidPublishingTransitionError):
            transition_publishing_job(job.pk, PublishingJobStatus.PUBLISHED, actor="op_55")

        transition_publishing_job(job.pk, PublishingJobStatus.QUEUED, actor="op_55")
        transition_publishing_job(job.pk, PublishingJobStatus.CANCELLED, actor="op_55")
        with self.assertRaises(InvalidPublishingTransitionError):
            transition_publishing_job(job.pk, PublishingJobStatus.UPLOADING, actor="op_55")

    def _confirm_job_for_test(self, job: PublishingJob, operator: str = "op_55"):
        job.final_confirmation_operator = operator
        job.final_confirmed_at = timezone.now()
        job.confirmation_snapshot = {
            "release_package_id": job.release_package_id,
            "channel_connection_id": job.channel_connection_id,
            "idempotency_key": job.idempotency_key,
        }
        job.save(update_fields=["final_confirmation_operator", "final_confirmed_at", "confirmation_snapshot"])
        return transition_publishing_job(job.pk, PublishingJobStatus.QUEUED, actor=operator)

    def test_successful_simulated_upload_and_no_external_evidence(self):
        job, _ = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
            chunk_size_bytes=32000,
        )
        self._confirm_job_for_test(job)

        pre = publish_preflight_task.delay(
            release_package_id=self.pkg.pk,
            channel_connection_id=self.channel.pk,
            idempotency_key=job.idempotency_key,
            job_id=job.pk,
        ).get()
        self.assertTrue(pre["passed"])

        init_res = publish_initiate_task.delay(job.pk, actor="op_55").get()
        self.assertEqual(init_res["status"], "initiated")
        self.assertTrue(init_res["is_simulated"])

        up_res = publish_upload_chunks_task.delay(job.pk, actor="op_55").get()
        self.assertEqual(up_res["status"], "uploaded")
        self.assertFalse(up_res["verified_externally"])

        proc_res = publish_verify_processing_task.delay(job.pk, actor="op_55").get()
        self.assertEqual(proc_res["state"], "PROCESSING_COMPLETE")

        pub_res = publish_verify_publication_task.delay(job.pk, actor="op_55").get()
        self.assertEqual(pub_res["status"], "simulated_complete")
        self.assertFalse(pub_res["verified_externally"])
        self.assertEqual(pub_res["youtube_video_id"], "")
        self.assertIsNone(pub_res["actual_published_at"])

        job.refresh_from_db()
        self.pkg.refresh_from_db()
        self.assertEqual(job.publishing_status, PublishingJobStatus.SIMULATED_COMPLETE)
        self.assertIsNotNone(job.simulation_completed_at)
        self.assertEqual(job.bytes_uploaded, self.video_path.stat().st_size)
        self.assertEqual(job.upload_progress, 100)
        self.assertEqual(job.external_video_id, "")
        self.assertIsNone(job.actual_published_at)
        self.assertEqual(YouTubeVideo.objects.count(), 0)
        self.assertNotEqual(self.pkg.status, ReleasePackageStatus.PUBLISHED)

    def test_partial_upload_recovery_worker_restart_and_duplicate_delivery(self):
        job, _ = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
            chunk_size_bytes=40000,
        )
        self._confirm_job_for_test(job)
        publish_initiate_task.delay(job.pk).get()

        # Simulate worker stopping after 1 chunk (40,000 bytes)
        partial = publish_upload_chunks_task.delay(job.pk, max_chunks_per_run=1).get()
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["bytes_uploaded"], 40000)

        # Simulate duplicate task delivery at same offset & provider ahead by 10000 bytes
        provider = get_upload_provider("simulation")
        job.refresh_from_db()
        provider.upload_chunk(
            session_id=job.upload_session_id,
            chunk_data=b"X" * 10000,
            offset=40000,
            total_bytes=job.total_bytes,
        )
        # Task reconciles authoritative offset (50000) and finishes remaining bytes
        done = publish_upload_chunks_task.delay(job.pk).get()
        self.assertEqual(done["status"], "uploaded")
        job.refresh_from_db()
        self.assertEqual(job.bytes_uploaded, self.video_path.stat().st_size)

        # Duplicate delivery after completion is a safe noop
        dup = publish_upload_chunks_task.delay(job.pk).get()
        self.assertEqual(dup["status"], "noop")

    def test_reconcile_session_expiration_processing_failure_and_ambiguous_completion(self):
        # 1. Ambiguous completion
        job_amb, _ = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
            chunk_size_bytes=60000,
        )
        job_amb.provider_metadata = {"fault_injection": {"ambiguous_finalize": True}}
        job_amb.save(update_fields=["provider_metadata"])
        self._confirm_job_for_test(job_amb)
        publish_initiate_task.delay(job_amb.pk).get()
        amb_res = publish_upload_chunks_task.delay(job_amb.pk).get()
        self.assertEqual(amb_res["status"], "ambiguous")
        job_amb.refresh_from_db()
        self.assertEqual(job_amb.publishing_status, PublishingJobStatus.PUBLICATION_UNKNOWN)

        # Reconcile ambiguous job -> preserves PUBLICATION_UNKNOWN without creating YouTubeVideo
        rec = publish_reconcile_task.delay(job_id=job_amb.pk).get()
        self.assertEqual(rec["results"][0]["action"], "unknown_requires_evidence")
        self.assertEqual(YouTubeVideo.objects.count(), 0)

        # 2. Processing failure on v2
        self.pkg.version_number = 2
        self.pkg.save(update_fields=["version_number"])
        transition_publishing_job(job_amb.pk, PublishingJobStatus.FAILED, actor="reconciler")

        job_fail, _ = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
            chunk_size_bytes=60000,
        )
        job_fail.provider_metadata = {"simulate_processing_state": "PROCESSING_FAILED"}
        job_fail.save(update_fields=["provider_metadata"])
        self._confirm_job_for_test(job_fail)
        publish_initiate_task.delay(job_fail.pk).get()
        publish_upload_chunks_task.delay(job_fail.pk).get()
        proc_fail = publish_verify_processing_task.delay(job_fail.pk).get()
        self.assertEqual(proc_fail["status"], "failed")
        job_fail.refresh_from_db()
        self.assertEqual(job_fail.publishing_status, PublishingJobStatus.FAILED)

        # 3. Session expiration on v3
        self.pkg.version_number = 3
        self.pkg.save(update_fields=["version_number"])
        job_exp, _ = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
            chunk_size_bytes=60000,
        )
        self._confirm_job_for_test(job_exp)
        publish_initiate_task.delay(job_exp.pk).get()
        job_exp.refresh_from_db()
        cache.delete(f"midnight_echo:sim_upload_session:{job_exp.upload_session_id}")
        rec_exp = publish_reconcile_task.delay(job_id=job_exp.pk).get()
        self.assertEqual(rec_exp["results"][0]["action"], "paused_session_expired")
        job_exp.refresh_from_db()
        self.assertEqual(job_exp.publishing_status, PublishingJobStatus.UPLOAD_PAUSED)

    def test_monitoring_api_permissions_and_token_leakage_prevention(self):
        job, _ = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="owner_55",
        )
        client = APIClient()

        # Unauthenticated rejected
        resp_anon = client.get("/api/v1/publishing/jobs/")
        self.assertIn(resp_anon.status_code, (401, 403))

        # Other user cannot see or access job
        client.force_authenticate(user=self.other_user)
        resp_other_list = client.get("/api/v1/publishing/jobs/")
        self.assertEqual(resp_other_list.status_code, 200)
        self.assertEqual(resp_other_list.json()["count"], 0)
        resp_other_detail = client.get(f"/api/v1/publishing/jobs/{job.pk}/")
        self.assertEqual(resp_other_detail.status_code, 403)

        # Owner can view list, detail, progress, events, simulation & reconciliation status
        client.force_authenticate(user=self.owner)
        resp_list = client.get("/api/v1/publishing/jobs/")
        self.assertEqual(resp_list.status_code, 200)
        self.assertEqual(resp_list.json()["count"], 1)

        resp_detail = client.get(f"/api/v1/publishing/jobs/{job.pk}/")
        self.assertEqual(resp_detail.status_code, 200)
        body_text = str(resp_detail.json())
        self.assertNotIn("SECRET_ACCESS_TOKEN", body_text)
        self.assertNotIn("SECRET_REFRESH_TOKEN", body_text)
        self.assertNotIn("resumable_upload_uri", resp_detail.json())

        self.assertEqual(client.get(f"/api/v1/publishing/jobs/{job.pk}/progress/").status_code, 200)
        self.assertEqual(client.get(f"/api/v1/publishing/jobs/{job.pk}/events/").status_code, 200)
        sim_resp = client.get("/api/v1/publishing/simulation-status/")
        self.assertEqual(sim_resp.status_code, 200)
        self.assertFalse(sim_resp.json()["youtube_publishing_enabled"])
        self.assertEqual(client.get("/api/v1/publishing/reconciliation-status/").status_code, 200)
