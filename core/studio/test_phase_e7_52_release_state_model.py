from __future__ import annotations

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from agents.release_studio import resolve_publication_evidence
from studio.models import (
    AudioValidation,
    ExecutionStatus,
    LyricsVersion,
    MusicGeneration,
    PipelineState,
    ProductionProject,
    PublishingJob,
    ReleasePackageStatus,
    SEOData,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    YouTubeReleaseAuditLog,
    YouTubeReleasePackage,
    YouTubeVideo,
)


class ReleaseStateModelPhaseE752Tests(APITestCase):
    def setUp(self):
        self.operator = User.objects.create_user(username="st_op", password="pw", is_staff=True)
        self.viewer = User.objects.create_user(username="st_viewer", password="pw", is_staff=False)
        self.project = ProductionProject.objects.create(
            owner=self.viewer,
            title="State Model Test Track",
            language="English",
            target_genre="Ambient",
            current_state=PipelineState.VIDEO_GENERATION,
        )
        self.lyrics = LyricsVersion.objects.create(
            project=self.project, version_number=1, language="English", content="Lyrics", is_approved=True
        )
        self.mg = MusicGeneration.objects.create(
            project=self.project,
            lyrics_version=self.lyrics,
            version_number=1,
            duration_seconds=120.0,
            audio_file_path="media/test/audio.mp3",
            is_approved=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.av = AudioValidation.objects.create(music_generation=self.mg, passed=True, overall_score=100.0)
        self.sb = VideoStoryboard.objects.create(
            project=self.project, music_generation=self.mg, version_number=1, is_approved=True
        )
        self.vg = VideoGeneration.objects.create(
            project=self.project,
            storyboard=self.sb,
            version_number=1,
            output_file_path="media/test/v.mp4",
            status=ExecutionStatus.COMPLETED,
            is_approved=True,
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            version_number=1,
            concept_name="Sunrise",
            aspect_ratio="16:9",
            width=1280,
            height=720,
            validation_passed=True,
            is_selected=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.pkg = YouTubeReleasePackage.objects.create(
            project=self.project,
            music_generation=self.mg,
            audio_validation=self.av,
            storyboard=self.sb,
            video_generation=self.vg,
            video_master_path="media/test/v.mp4",
            video_master_label="V3 Clean Master",
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.READY_FOR_REVIEW,
            youtube_title="State Model Test Track",
            description="A" * 80,
            tags=["ambient", "sunrise", "music"],
            hashtags=["#Ambient"],
            pinned_comment="Welcome",
            community_post="Preview",
            shorts_title="Test #Shorts",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
        )

    def test_authorization_requires_approval_operator_and_sets_publish_authorized(self):
        # Non-operator blocked
        self.client.force_authenticate(user=self.viewer)
        r_nonop = self.client.post(f"/api/v1/projects/{self.project.pk}/release/authorize-publish/")
        self.assertEqual(r_nonop.status_code, status.HTTP_403_FORBIDDEN)

        # Operator cannot authorize before approval
        self.client.force_authenticate(user=self.operator)
        r_pre = self.client.post(f"/api/v1/projects/{self.project.pk}/release/authorize-publish/")
        self.assertEqual(r_pre.status_code, status.HTTP_400_BAD_REQUEST)

        # Operator approves -> APPROVED
        r_appr = self.client.post(
            f"/api/v1/projects/{self.project.pk}/release/status/",
            {"status": "approved"},
            format="json",
        )
        self.assertEqual(r_appr.status_code, status.HTTP_200_OK)
        self.assertEqual(r_appr.json()["status"], ReleasePackageStatus.APPROVED)

        # Operator authorizes publish -> PUBLISH_AUTHORIZED (never PUBLISHED)
        r_auth = self.client.post(f"/api/v1/projects/{self.project.pk}/release/authorize-publish/")
        self.assertEqual(r_auth.status_code, status.HTTP_200_OK)
        data = r_auth.json()
        self.assertEqual(data["status"], ReleasePackageStatus.PUBLISH_AUTHORIZED)
        self.assertEqual(data["publication_evidence"]["effective_status"], ReleasePackageStatus.PUBLISH_AUTHORIZED)
        self.assertEqual(data["publication_evidence"]["display_label"], "Publish Authorized — Pending Upload")
        self.assertFalse(data["publication_evidence"]["verified_externally"])

    def test_publication_evidence_rules(self):
        # Missing YouTubeVideo when status=PUBLISHED -> Publication Status Unknown
        self.pkg.status = ReleasePackageStatus.PUBLISHED
        self.pkg.published_authorized_by = "st_op"
        self.pkg.save()
        ev1 = resolve_publication_evidence(self.pkg)
        self.assertEqual(ev1["effective_status"], ReleasePackageStatus.PUBLICATION_UNKNOWN)
        self.assertEqual(ev1["display_label"], "Publication Status Unknown")
        self.assertFalse(ev1["verified_externally"])

        # YouTubeVideo missing published_at -> Publication Status Unknown
        yt = YouTubeVideo.objects.create(
            project=self.project,
            youtube_video_id="dQw4w9WgXcQ",
            title="Test",
            published_at=None,
        )
        ev2 = resolve_publication_evidence(self.pkg)
        self.assertEqual(ev2["effective_status"], ReleasePackageStatus.PUBLICATION_UNKNOWN)
        self.assertFalse(ev2["verified_externally"])

        # YouTubeVideo with both youtube_video_id AND published_at -> Published Externally
        yt.published_at = timezone.now()
        yt.save()
        ev3 = resolve_publication_evidence(self.pkg)
        self.assertEqual(ev3["effective_status"], ReleasePackageStatus.PUBLISHED)
        self.assertEqual(ev3["display_label"], "Published Externally")
        self.assertTrue(ev3["verified_externally"])
        self.assertEqual(ev3["youtube_video_id"], "dQw4w9WgXcQ")

    def test_uploading_state_detected_from_active_job(self):
        self.pkg.status = ReleasePackageStatus.PUBLISH_AUTHORIZED
        self.pkg.save()
        seo = SEOData.objects.create(project=self.project, youtube_title="State Model Test Track")
        PublishingJob.objects.create(
            project=self.project,
            video_generation=self.vg,
            thumbnail=self.thumb,
            seo_data=seo,
            status=ExecutionStatus.RUNNING,
            is_approved=True,
        )
        ev = resolve_publication_evidence(self.pkg)
        self.assertEqual(ev["effective_status"], ReleasePackageStatus.UPLOADING)
        self.assertEqual(ev["display_label"], "Upload in Progress")
        self.assertFalse(ev["verified_externally"])

    def test_migration_logic_preserves_timestamps_and_audit_logs(self):
        from importlib import import_module

        mig = import_module(
            "studio.migrations.0014_alter_youtubereleasepackage_status_and_migrate_authorized"
        )
        now = timezone.now()
        self.pkg.status = ReleasePackageStatus.PUBLISHED
        self.pkg.approved_by = "Sudipbera083"
        self.pkg.approved_at = now
        self.pkg.published_authorized_by = "Sudipbera083"
        self.pkg.published_authorized_at = now
        self.pkg.save()
        YouTubeReleaseAuditLog.objects.create(
            release_package=self.pkg, action="publish_authorized", actor="Sudipbera083"
        )

        from django.apps import apps

        mig.forwards_migrate_authorized(apps, None)
        self.pkg.refresh_from_db()
        self.assertEqual(self.pkg.status, ReleasePackageStatus.PUBLISH_AUTHORIZED)
        self.assertEqual(self.pkg.approved_by, "Sudipbera083")
        self.assertEqual(self.pkg.published_authorized_by, "Sudipbera083")
        self.assertEqual(self.pkg.audit_logs.filter(action="publish_authorized").count(), 1)
