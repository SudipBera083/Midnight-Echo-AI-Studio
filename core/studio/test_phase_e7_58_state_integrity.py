from __future__ import annotations

from pathlib import Path
import tempfile

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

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
    publish_upload_chunks_task,
    publish_verify_processing_task,
    publish_verify_publication_task,
)


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    YOUTUBE_PUBLISHING_ENABLED=False,
    YOUTUBE_UPLOAD_PROVIDER="simulation",
)
class SimulationStateIntegrityPhaseE758Tests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

        self.operator = User.objects.create_user(username="op_58", password="pw", is_staff=True)
        grp, _ = Group.objects.get_or_create(name="studio_operator")
        self.operator.groups.add(grp)

        self.project = ProductionProject.objects.create(title="Phase E7.58 Track", owner=self.operator)
        self.video_path = Path(self.tmpdir.name) / "master.mp4"
        self.video_path.write_bytes(b"SIMVIDEO58" * 5000)
        self.thumb_path = Path(self.tmpdir.name) / "thumb.jpg"
        Image.new("RGB", (1280, 720), color=(10, 20, 30)).save(self.thumb_path)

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
            channel_id="UC_E758",
            channel_title="Test Channel 58",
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
            youtube_title="Phase E7.58 Title",
            description="Description",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="op_58",
            published_authorized_by="op_58",
        )

    def test_simulation_ends_in_simulated_complete_and_cannot_publish(self):
        job, _ = create_or_get_publishing_job(
            release_pkg=self.pkg, channel_conn=self.channel, initiating_operator="op_58"
        )
        job.final_confirmation_operator = "op_58"
        job.final_confirmed_at = timezone.now()
        job.confirmation_snapshot = {
            "release_package_id": job.release_package_id,
            "channel_connection_id": job.channel_connection_id,
            "idempotency_key": job.idempotency_key,
        }
        job.save(update_fields=["final_confirmation_operator", "final_confirmed_at", "confirmation_snapshot"])
        transition_publishing_job(job.pk, PublishingJobStatus.QUEUED, actor="op_58")
        publish_initiate_task.delay(job.pk).get()
        publish_upload_chunks_task.delay(job.pk).get()
        publish_verify_processing_task.delay(job.pk).get()
        res = publish_verify_publication_task.delay(job.pk).get()

        self.assertEqual(res["publishing_status"], PublishingJobStatus.SIMULATED_COMPLETE)
        self.assertFalse(res["verified_externally"])

        job.refresh_from_db()
        self.pkg.refresh_from_db()
        self.assertEqual(job.publishing_status, PublishingJobStatus.SIMULATED_COMPLETE)
        self.assertIsNotNone(job.simulation_completed_at)
        self.assertIsNone(job.actual_published_at)
        self.assertEqual(job.external_video_id, "")
        self.assertEqual(YouTubeVideo.objects.count(), 0)
        self.assertNotEqual(self.pkg.status, ReleasePackageStatus.PUBLISHED)

        # Duplicate completion task is idempotent
        res_dup = publish_verify_publication_task.delay(job.pk).get()
        self.assertEqual(res_dup["publishing_status"], PublishingJobStatus.SIMULATED_COMPLETE)

        # SIMULATED_COMPLETE is terminal
        with self.assertRaises(InvalidPublishingTransitionError):
            transition_publishing_job(job.pk, PublishingJobStatus.PUBLISHED, actor="op_58")
        with self.assertRaises(InvalidPublishingTransitionError):
            transition_publishing_job(job.pk, PublishingJobStatus.QUEUED, actor="op_58")

        # Reconciliation preserves terminal state
        rec = publish_reconcile_task.delay(job_id=job.pk).get()
        self.assertEqual(rec["results"][0]["action"], "skipped_terminal")

        # API & serializer expose integrity fields
        client = APIClient()
        client.force_authenticate(user=self.operator)
        detail = client.get(f"/api/v1/publishing/jobs/{job.pk}/").json()
        self.assertTrue(detail["is_simulated"])
        self.assertIsNotNone(detail["simulation_completed_at"])
        self.assertFalse(detail["verified_externally"])
        self.assertEqual(detail["effective_status"], PublishingJobStatus.SIMULATED_COMPLETE)
        self.assertEqual(detail["display_label"], "Simulation Complete — Not Published to YouTube")

    def test_simulated_vs_real_transition_guards_and_unknown_preservation(self):
        # Simulated job cannot transition from PROCESSING to PUBLISHED
        job_sim, _ = create_or_get_publishing_job(
            release_pkg=self.pkg, channel_conn=self.channel, initiating_operator="op_58"
        )
        transition_publishing_job(job_sim.pk, PublishingJobStatus.QUEUED, actor="op_58")
        transition_publishing_job(job_sim.pk, PublishingJobStatus.UPLOADING, actor="op_58")
        transition_publishing_job(job_sim.pk, PublishingJobStatus.PROCESSING, actor="op_58")
        with self.assertRaises(InvalidPublishingTransitionError):
            transition_publishing_job(job_sim.pk, PublishingJobStatus.PUBLISHED, actor="op_58")

        # Real-provider job cannot transition to SIMULATED_COMPLETE
        self.pkg.version_number = 2
        self.pkg.save(update_fields=["version_number"])
        transition_publishing_job(job_sim.pk, PublishingJobStatus.FAILED, actor="op_58")

        job_real, _ = create_or_get_publishing_job(
            release_pkg=self.pkg, channel_conn=self.channel, initiating_operator="op_58"
        )
        job_real.is_simulated = False
        job_real.provider_mode = "youtube_v3"
        job_real.save(update_fields=["is_simulated", "provider_mode"])
        transition_publishing_job(job_real.pk, PublishingJobStatus.QUEUED, actor="op_58")
        transition_publishing_job(job_real.pk, PublishingJobStatus.UPLOADING, actor="op_58")
        transition_publishing_job(job_real.pk, PublishingJobStatus.PROCESSING, actor="op_58")
        with self.assertRaises(InvalidPublishingTransitionError):
            transition_publishing_job(job_real.pk, PublishingJobStatus.SIMULATED_COMPLETE, actor="op_58")

        # Ambiguous real completion becomes PUBLICATION_UNKNOWN and is not converted to SIMULATED_COMPLETE
        transition_publishing_job(job_real.pk, PublishingJobStatus.PUBLICATION_UNKNOWN, actor="op_58")
        job_real.refresh_from_db()
        self.assertEqual(job_real.publishing_status, PublishingJobStatus.PUBLICATION_UNKNOWN)
        self.assertIsNone(job_real.simulation_completed_at)
