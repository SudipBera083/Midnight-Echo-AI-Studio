from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import tempfile

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from ai_providers.youtube_upload_provider import SimulatedYouTubeUploadProvider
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
    create_or_get_publishing_job,
    transition_publishing_job,
)
from studio.publishing_tasks import (
    publish_initiate_task,
    publish_reconcile_task,
)


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    YOUTUBE_PUBLISHING_ENABLED=False,
    YOUTUBE_UPLOAD_PROVIDER="simulation",
    YOUTUBE_UPLOAD_STALE_SECONDS=60,
)
class ActivationGatePhaseE764Tests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

        self.operator = User.objects.create_user(username="op_64", password="pw", is_staff=True)
        grp, _ = Group.objects.get_or_create(name="studio_operator")
        self.operator.groups.add(grp)

        self.other_user = User.objects.create_user(username="other_64", password="pw")

        self.project = ProductionProject.objects.create(title="Phase E7.64 Track", owner=self.operator)
        self.video_path = Path(self.tmpdir.name) / "master.mp4"
        self.video_path.write_bytes(b"SIMVIDEO64" * 4000)
        self.thumb_path = Path(self.tmpdir.name) / "thumb.jpg"
        Image.new("RGB", (1280, 720), color=(20, 30, 40)).save(self.thumb_path)

        self.lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", content="Verse", is_approved=True
        )
        self.mg = MusicGeneration.objects.create(project=self.project, lyrics_version=self.lyrics)
        self.sb = VideoStoryboard.objects.create(project=self.project, music_generation=self.mg)
        self.vg = VideoGeneration.objects.create(
            project=self.project, storyboard=self.sb, output_file_path=str(self.video_path), is_approved=True
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project, file_path=str(self.thumb_path), width=1280, height=720, validation_passed=True
        )
        self.channel = YouTubeChannelConnection.objects.create(
            owner=self.operator,
            channel_id="UC_E764",
            channel_title="Test Channel 64",
            status=YouTubeChannelStatus.CONNECTED,
        )
        self.pkg = YouTubeReleasePackage.objects.create(
            project=self.project,
            video_generation=self.vg,
            video_master_path=str(self.video_path),
            video_master_metrics={"duration_seconds": 60.0},
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            version_number=1,
            youtube_title="Phase E7.64 Title",
            description="Description",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="op_64",
            published_authorized_by="op_64",
        )

    def _confirm_snapshot(self, job: PublishingJob) -> dict:
        return {
            "release_package_id": job.release_package_id,
            "release_version": self.pkg.version_number,
            "channel_connection_id": job.channel_connection_id,
            "video_master_path": str(self.video_path),
            "thumbnail_id": self.thumb.pk,
            "youtube_title": self.pkg.youtube_title,
            "privacy_status": "private",
            "ai_disclosure_confirmed": True,
            "idempotency_key": job.idempotency_key,
        }

    def test_celery_beat_schedule_has_conservative_reconcile(self):
        entry = settings.CELERY_BEAT_SCHEDULE.get("periodic-publishing-reconcile")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["task"], "studio.publish_reconcile")
        self.assertGreaterEqual(float(entry["schedule"]), 60.0)

    def test_reconcile_sweep_no_pending_jobs_and_overlap_lock(self):
        res = publish_reconcile_task()
        self.assertEqual(res["reconciled_count"], 0)
        self.assertEqual(res["results"], [])

        # Simulate another Beat worker holding the sweep lock
        cache.set("midnight_echo:lock:publish:reconcile_sweep", "1", timeout=60)
        locked_res = publish_reconcile_task()
        self.assertEqual(locked_res["skipped"], "lock_held")
        self.assertEqual(locked_res["reconciled_count"], 0)

    def test_reconcile_skips_simulated_complete_and_preserves_unknown(self):
        job_sim, _ = create_or_get_publishing_job(
            release_pkg=self.pkg, channel_conn=self.channel, initiating_operator="op_64"
        )
        job_sim.publishing_status = PublishingJobStatus.SIMULATED_COMPLETE
        job_sim.save(update_fields=["publishing_status"])

        res_sim = publish_reconcile_task(job_id=job_sim.pk)
        self.assertEqual(res_sim["results"][0]["action"], "skipped_terminal")
        job_sim.refresh_from_db()
        self.assertEqual(job_sim.publishing_status, PublishingJobStatus.SIMULATED_COMPLETE)

        # Create a distinct project + release for PUBLICATION_UNKNOWN test
        proj2 = ProductionProject.objects.create(title="Phase E7.64 Unknown Track", owner=self.operator)
        pkg2 = YouTubeReleasePackage.objects.create(
            project=proj2,
            video_generation=self.vg,
            video_master_path=str(self.video_path),
            video_master_metrics={"duration_seconds": 60.0},
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            version_number=2,
            youtube_title="Phase E7.64 Unknown",
            description="Description",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="op_64",
            published_authorized_by="op_64",
        )
        total = self.video_path.stat().st_size
        sess = SimulatedYouTubeUploadProvider().initiate_session(
            job_id=999,
            total_bytes=total,
            chunk_size_bytes=16384,
            metadata={},
        )
        SimulatedYouTubeUploadProvider().upload_chunk(
            session_id=sess.session_id,
            chunk_data=self.video_path.read_bytes(),
            offset=0,
            total_bytes=total,
        )

        job_unk, _ = create_or_get_publishing_job(
            release_pkg=pkg2, channel_conn=self.channel, initiating_operator="op_64"
        )
        job_unk.publishing_status = PublishingJobStatus.PUBLICATION_UNKNOWN
        job_unk.upload_session_id = sess.session_id
        job_unk.total_bytes = total
        job_unk.bytes_uploaded = total
        job_unk.last_confirmed_offset = total
        job_unk.save()

        res_unk = publish_reconcile_task(job_id=job_unk.pk)
        self.assertEqual(res_unk["results"][0]["action"], "unknown_requires_evidence")
        job_unk.refresh_from_db()
        self.assertEqual(job_unk.publishing_status, PublishingJobStatus.PUBLICATION_UNKNOWN)

    def test_reconcile_expired_session_and_interrupted_upload(self):
        total = self.video_path.stat().st_size
        sess = SimulatedYouTubeUploadProvider().initiate_session(
            job_id=998,
            total_bytes=total,
            chunk_size_bytes=16384,
            metadata={},
        )
        SimulatedYouTubeUploadProvider().upload_chunk(
            session_id=sess.session_id,
            chunk_data=self.video_path.read_bytes()[:16384],
            offset=0,
            total_bytes=total,
        )

        job, _ = create_or_get_publishing_job(
            release_pkg=self.pkg, channel_conn=self.channel, initiating_operator="op_64"
        )
        job.publishing_status = PublishingJobStatus.UPLOADING
        job.upload_session_id = sess.session_id
        job.total_bytes = total
        job.bytes_uploaded = 0
        job.last_confirmed_offset = 0
        job.save()
        PublishingJob.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(minutes=10))

        # Beat sweep (job_id=None) should reconcile authoritative offset and pause for resume
        res = publish_reconcile_task()
        self.assertEqual(res["reconciled_count"], 1)
        self.assertEqual(res["results"][0]["action"], "ready_to_resume")
        job.refresh_from_db()
        self.assertEqual(job.publishing_status, PublishingJobStatus.UPLOAD_PAUSED)
        self.assertEqual(job.last_confirmed_offset, 16384)

        # Now expire the session and reconcile again
        cache.delete(SimulatedYouTubeUploadProvider()._cache_key(sess.session_id))
        PublishingJob.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(minutes=10))
        res_exp = publish_reconcile_task()
        self.assertEqual(res_exp["results"][0]["action"], "paused_session_expired")

    def test_emergency_shutdown_blocks_real_initiation_and_preserves_state(self):
        job, _ = create_or_get_publishing_job(
            release_pkg=self.pkg,
            channel_conn=self.channel,
            initiating_operator="op_64",
        )
        job.provider_mode = "youtube_v3"
        job.publishing_status = PublishingJobStatus.QUEUED
        job.is_simulated = False
        job.final_confirmation_operator = "op_64"
        job.final_confirmed_at = timezone.now()
        job.confirmation_snapshot = self._confirm_snapshot(job)
        job.upload_session_id = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=preserved"
        job.total_bytes = 50000
        job.bytes_uploaded = 262144
        job.last_confirmed_offset = 262144
        job.save()

        yt_vid = YouTubeVideo.objects.create(
            project=self.project,
            youtube_video_id="YT_PRESERVED_64",
            title="Preserved Video",
        )

        # Attempt initiation while YOUTUBE_PUBLISHING_ENABLED=False must fail closed
        init_res = publish_initiate_task(job.pk)
        self.assertEqual(init_res["status"], "failed")

        # Reconcile an already in-progress real job while YOUTUBE_PUBLISHING_ENABLED=False
        # must preserve session/offset/YouTubeVideo without calling external provider
        job.publishing_status = PublishingJobStatus.UPLOADING
        job.error_classification = ""
        job.error_message = ""
        job.save(update_fields=["publishing_status", "error_classification", "error_message"])
        rec_res = publish_reconcile_task(job_id=job.pk)
        self.assertEqual(rec_res["results"][0]["action"], "skipped_publishing_disabled")

        job.refresh_from_db()
        self.assertEqual(job.last_confirmed_offset, 262144)
        self.assertEqual(job.upload_session_id, "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=preserved")
        self.assertTrue(YouTubeVideo.objects.filter(pk=yt_vid.pk).exists())

    def test_human_authorization_bypass_negative_matrix(self):
        # 1. Missing final confirmation blocks initiation
        job, _ = create_or_get_publishing_job(
            release_pkg=self.pkg, channel_conn=self.channel, initiating_operator="op_64"
        )
        transition_publishing_job(job.pk, PublishingJobStatus.QUEUED, actor="bypass_test", event_type="forced")
        res = publish_initiate_task(job.pk)
        self.assertEqual(res["status"], "failed")
        job.refresh_from_db()
        self.assertIn("confirmation", (job.error_message or "").lower())

        # 2. Cancelled job cannot restart
        proj_cancel = ProductionProject.objects.create(title="Phase E7.64 Cancel Track", owner=self.operator)
        pkg_cancel = YouTubeReleasePackage.objects.create(
            project=proj_cancel,
            video_generation=self.vg,
            video_master_path=str(self.video_path),
            video_master_metrics={"duration_seconds": 60.0},
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            version_number=1,
            youtube_title="Phase E7.64 Cancel",
            description="Description",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="op_64",
            published_authorized_by="op_64",
        )
        job_cancel, _ = create_or_get_publishing_job(
            release_pkg=pkg_cancel, channel_conn=self.channel, initiating_operator="op_64"
        )
        transition_publishing_job(job_cancel.pk, PublishingJobStatus.CANCELLED, actor="op_64", event_type="cancelled")
        with self.assertRaises(InvalidPublishingTransitionError):
            transition_publishing_job(job_cancel.pk, PublishingJobStatus.QUEUED, actor="op_64", event_type="restart")

        # 3. Non-owner cannot confirm via API
        proj3 = ProductionProject.objects.create(title="Phase E7.64 Authz Track", owner=self.operator)
        pkg2 = YouTubeReleasePackage.objects.create(
            project=proj3,
            video_generation=self.vg,
            video_master_path=str(self.video_path),
            video_master_metrics={"duration_seconds": 60.0},
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            version_number=3,
            youtube_title="Phase E7.64 Authz",
            description="Description",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="op_64",
            published_authorized_by="op_64",
        )
        job2, _ = create_or_get_publishing_job(
            release_pkg=pkg2, channel_conn=self.channel, initiating_operator="op_64"
        )
        client = APIClient()
        client.force_authenticate(user=self.other_user)
        resp = client.post(f"/api/v1/publishing/console/{job2.pk}/confirm/", {"confirmation_note": "hijack"}, format="json")
        self.assertIn(resp.status_code, (403, 404))
