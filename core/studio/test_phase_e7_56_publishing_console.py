from __future__ import annotations

from pathlib import Path
import tempfile

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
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


@override_settings(
    CELERY_TASK_ALWAYS_EAGER=True,
    YOUTUBE_PUBLISHING_ENABLED=False,
    YOUTUBE_UPLOAD_PROVIDER="simulation",
)
class PublishingConsolePhaseE756Tests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

        self.operator = User.objects.create_user(username="op_56", password="pw", is_staff=True)
        op_group, _ = Group.objects.get_or_create(name="studio_operator")
        self.operator.groups.add(op_group)

        self.regular_user = User.objects.create_user(username="user_56", password="pw", is_staff=False)
        self.other_user = User.objects.create_user(username="other_56", password="pw", is_staff=False)

        self.project = ProductionProject.objects.create(
            title="Phase E7.56 Console Track",
            owner=self.operator,
            language="English",
            target_genre="Ambient",
        )
        self.other_project = ProductionProject.objects.create(
            title="Other Owner Track",
            owner=self.other_user,
        )

        self.video_path = Path(self.tmpdir.name) / "master_v4.mp4"
        self.video_path.write_bytes(b"SIMVIDEO56" * 8000)

        self.thumb_path = Path(self.tmpdir.name) / "thumb.jpg"
        Image.new("RGB", (1280, 720), color=(15, 25, 45)).save(self.thumb_path)

        self.lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", content="Verse", is_approved=True
        )
        self.mg = MusicGeneration.objects.create(project=self.project, lyrics_version=self.lyrics)
        self.sb = VideoStoryboard.objects.create(project=self.project, music_generation=self.mg)
        self.vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.sb,
            output_file_path=str(self.video_path),
            is_approved=True,
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            file_path=str(self.thumb_path),
            width=1280,
            height=720,
            validation_passed=True,
        )
        self.channel = YouTubeChannelConnection.objects.create(
            owner=self.operator,
            channel_id="UC_E756_CHAN",
            channel_title="Midnight Echo Console Channel",
            encrypted_access_token="SECRET_TOKEN_E756",
            status=YouTubeChannelStatus.CONNECTED,
        )
        self.pkg = YouTubeReleasePackage.objects.create(
            project=self.project,
            video_generation=self.vg,
            video_master_path=str(self.video_path),
            video_master_label="V4 Clean Master",
            video_master_metrics={"duration_seconds": 120.0},
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            version_number=1,
            youtube_title="Midnight Echo — Console Test",
            description="Simulated release test.",
            tags=["ambient"],
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="op_56",
            published_authorized_by="op_56",
        )
        self.ineligible_pkg = YouTubeReleasePackage.objects.create(
            project=self.other_project,
            status=ReleasePackageStatus.DRAFT,
            youtube_title="Draft Release",
        )

    def test_options_and_preflight_validation_rejections(self):
        client = APIClient()
        client.force_authenticate(user=self.operator)

        opt_resp = client.get("/api/v1/publishing/console/options/")
        self.assertEqual(opt_resp.status_code, 200)
        releases = opt_resp.json()["releases"]
        eligible_map = {r["id"]: r["eligible"] for r in releases}
        self.assertTrue(eligible_map[self.pkg.pk])
        self.assertFalse(eligible_map[self.ineligible_pkg.pk])

        # Ineligible release rejection
        res_inelig = client.post(
            "/api/v1/publishing/console/prepare/",
            {"release_package_id": self.ineligible_pkg.pk, "channel_connection_id": self.channel.pk, "visibility": "private"},
            format="json",
        )
        self.assertEqual(res_inelig.status_code, 400)
        self.assertEqual(PublishingJob.objects.count(), 0)

        # Invalid channel rejection
        self.channel.status = YouTubeChannelStatus.REVOKED
        self.channel.save(update_fields=["status"])
        res_ch = client.post(
            "/api/v1/publishing/console/prepare/",
            {"release_package_id": self.pkg.pk, "channel_connection_id": self.channel.pk, "visibility": "private"},
            format="json",
        )
        self.assertEqual(res_ch.status_code, 400)
        self.assertEqual(PublishingJob.objects.count(), 0)
        self.channel.status = YouTubeChannelStatus.CONNECTED
        self.channel.save(update_fields=["status"])

        # Invalid video rejection
        self.pkg.video_master_path = str(Path(self.tmpdir.name) / "missing.mp4")
        self.pkg.save(update_fields=["video_master_path"])
        res_vid = client.post(
            "/api/v1/publishing/console/prepare/",
            {"release_package_id": self.pkg.pk, "channel_connection_id": self.channel.pk, "visibility": "private"},
            format="json",
        )
        self.assertEqual(res_vid.status_code, 400)
        self.pkg.video_master_path = str(self.video_path)
        self.pkg.save(update_fields=["video_master_path"])

        # Invalid thumbnail rejection
        self.thumb.validation_passed = False
        self.thumb.save(update_fields=["validation_passed"])
        res_th = client.post(
            "/api/v1/publishing/console/prepare/",
            {"release_package_id": self.pkg.pk, "channel_connection_id": self.channel.pk, "visibility": "private"},
            format="json",
        )
        self.assertEqual(res_th.status_code, 400)
        self.thumb.validation_passed = True
        self.thumb.save(update_fields=["validation_passed"])

        # Invalid metadata rejection
        self.pkg.youtube_title = ""
        self.pkg.save(update_fields=["youtube_title"])
        res_meta = client.post(
            "/api/v1/publishing/console/prepare/",
            {"release_package_id": self.pkg.pk, "channel_connection_id": self.channel.pk, "visibility": "private"},
            format="json",
        )
        self.assertEqual(res_meta.status_code, 400)
        self.pkg.youtube_title = "Midnight Echo — Console Test"
        self.pkg.save(update_fields=["youtube_title"])

        # Missing AI disclosure rejection
        self.pkg.ai_disclosure_confirmed = False
        self.pkg.save(update_fields=["ai_disclosure_confirmed"])
        res_ai = client.post(
            "/api/v1/publishing/console/prepare/",
            {"release_package_id": self.pkg.pk, "channel_connection_id": self.channel.pk, "visibility": "private"},
            format="json",
        )
        self.assertEqual(res_ai.status_code, 400)
        self.assertEqual(PublishingJob.objects.count(), 0)

    def test_two_stage_prepare_confirm_snapshot_idempotency_and_simulation_safety(self):
        client = APIClient()
        client.force_authenticate(user=self.operator)

        # Stage 1: Prepare creates PENDING_CONFIRMATION without starting tasks
        prep = client.post(
            "/api/v1/publishing/console/prepare/",
            {
                "release_package_id": self.pkg.pk,
                "channel_connection_id": self.channel.pk,
                "visibility": "unlisted",
                "publication_timezone": "UTC",
            },
            format="json",
        )
        self.assertEqual(prep.status_code, 201)
        job_id = prep.json()["job"]["id"]
        job = PublishingJob.objects.get(pk=job_id)
        self.assertEqual(job.publishing_status, PublishingJobStatus.PENDING_CONFIRMATION)
        self.assertEqual(job.bytes_uploaded, 0)
        self.assertEqual(job.final_confirmation_operator, "")

        # Review endpoint
        rev = client.get(f"/api/v1/publishing/console/{job_id}/review/")
        self.assertEqual(rev.status_code, 200)
        self.assertIn("SIMULATION", rev.json()["simulation_warning"])

        # Non-operator cannot confirm
        client.force_authenticate(user=self.regular_user)
        unauth_confirm = client.post(
            f"/api/v1/publishing/console/{job_id}/confirm/",
            {"confirm_publish": True},
            format="json",
        )
        self.assertEqual(unauth_confirm.status_code, 403)

        # Stage 2: Operator confirms (TransactionTestCase executes on_commit callbacks)
        client.force_authenticate(user=self.operator)
        conf = client.post(
            f"/api/v1/publishing/console/{job_id}/confirm/",
            {"confirm_publish": True, "confirmation_note": "Approved for simulation"},
            format="json",
        )
        self.assertEqual(conf.status_code, 202)
        self.assertFalse(conf.json()["already_confirmed"])

        job.refresh_from_db()
        self.pkg.refresh_from_db()
        self.assertEqual(job.final_confirmation_operator, "op_56")
        self.assertIsNotNone(job.final_confirmed_at)
        self.assertEqual(job.confirmation_note, "Approved for simulation")
        self.assertEqual(job.confirmation_snapshot["metadata"]["youtube_title"], "Midnight Echo — Console Test")
        self.assertNotIn("SECRET_TOKEN_E756", str(job.confirmation_snapshot))

        # Eager simulation workflow ran to SIMULATED_COMPLETE, no YouTubeVideo, no PUBLISHED
        self.assertEqual(job.publishing_status, PublishingJobStatus.SIMULATED_COMPLETE)
        self.assertIsNotNone(job.simulation_completed_at)
        self.assertEqual(YouTubeVideo.objects.count(), 0)
        self.assertNotEqual(self.pkg.status, ReleasePackageStatus.PUBLISHED)

        # Duplicate confirmation is idempotent
        dup_conf = client.post(
            f"/api/v1/publishing/console/{job_id}/confirm/",
            {"confirm_publish": True},
            format="json",
        )
        self.assertEqual(dup_conf.status_code, 200)
        self.assertTrue(dup_conf.json()["already_confirmed"])

        # Subsequent metadata change does not mutate confirmed snapshot
        self.pkg.youtube_title = "Modified Title After Confirm"
        self.pkg.save(update_fields=["youtube_title"])
        job.refresh_from_db()
        self.assertEqual(job.confirmation_snapshot["metadata"]["youtube_title"], "Midnight Echo — Console Test")

    def test_cancellation_and_unauthorized_isolation(self):
        client = APIClient()
        client.force_authenticate(user=self.operator)

        prep = client.post(
            "/api/v1/publishing/console/prepare/",
            {
                "release_package_id": self.pkg.pk,
                "channel_connection_id": self.channel.pk,
                "visibility": "private",
            },
            format="json",
        )
        job_id = prep.json()["job"]["id"]

        # Unauthorized user cannot review or cancel
        client.force_authenticate(user=self.other_user)
        self.assertEqual(client.get(f"/api/v1/publishing/console/{job_id}/review/").status_code, 403)
        self.assertEqual(client.post(f"/api/v1/publishing/console/{job_id}/cancel/").status_code, 403)

        # Operator cancels
        client.force_authenticate(user=self.operator)
        cancel_res = client.post(f"/api/v1/publishing/console/{job_id}/cancel/")
        self.assertEqual(cancel_res.status_code, 200)
        self.assertEqual(cancel_res.json()["job"]["publishing_status"], PublishingJobStatus.CANCELLED)

        # Cancelled job cannot be confirmed
        conf_after_cancel = client.post(
            f"/api/v1/publishing/console/{job_id}/confirm/",
            {"confirm_publish": True},
            format="json",
        )
        self.assertEqual(conf_after_cancel.status_code, 409)
