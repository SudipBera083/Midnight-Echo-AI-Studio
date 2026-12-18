from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from ai_providers.youtube_oauth import YOUTUBE_OAUTH_SCOPES, YouTubeOAuthManager
from ai_providers.youtube_upload_provider import (
    BaseHttpTransport,
    HttpResponse,
    RealYouTubeUploadProvider,
    UploadErrorClassification,
    UploadProviderError,
    YOUTUBE_CHUNK_ALIGNMENT_BYTES,
)
from studio.models import (
    LyricsVersion,
    MusicGeneration,
    ProductionProject,
    PublishingJob,
    PublishingJobEvent,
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
from studio.publishing_tasks import (
    publish_initiate_task,
    publish_upload_chunks_task,
    publish_verify_processing_task,
    publish_verify_publication_task,
)


class ScriptedTransport(BaseHttpTransport):
    def __init__(self, responses: list[HttpResponse]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def request(self, method, url, *, headers=None, data=None, params=None, timeout=30):
        self.calls.append({"method": method, "url": url, "headers": dict(headers or {}), "data": data, "params": params})
        if not self.responses:
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")
        return self.responses.pop(0)


class IndependentProtocolAuditPhaseE762Tests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.fernet_key = Fernet.generate_key().decode("utf-8")

        self.secrets_path = Path(self.tmpdir.name) / "client_secret.json"
        self.secrets_path.write_text(
            json.dumps(
                {
                    "web": {
                        "client_id": "audit-client",
                        "client_secret": "audit-secret",
                        "token_uri": "https://oauth2.googleapis.com/token",
                    }
                }
            ),
            encoding="utf-8",
        )

        self.op = User.objects.create_user(username="audit_op", password="pw", is_staff=True)
        grp, _ = Group.objects.get_or_create(name="studio_operator")
        self.op.groups.add(grp)

        self.channel = YouTubeChannelConnection.objects.create(
            owner=self.op,
            channel_id="UC_AUDIT_62",
            channel_title="Audit Channel",
            status=YouTubeChannelStatus.CONNECTED,
        )
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key):
            self.oauth_mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_path))
            self.oauth_mgr.store_channel_tokens(
                self.channel,
                access_token="audit_tok",
                refresh_token="audit_ref",
                expires_at=timezone.now() + timedelta(hours=1),
                scopes=YOUTUBE_OAUTH_SCOPES,
            )

    def _assert_no_network(self):
        return patch.multiple(
            "requests",
            request=lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Real requests.request prohibited")),
        )

    def test_chunk_alignment_and_range_validation(self):
        session_uri = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=chunk1"
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key), self._assert_no_network():
            p = RealYouTubeUploadProvider(
                channel_conn=self.channel,
                oauth_manager=self.oauth_mgr,
                http_transport=ScriptedTransport([HttpResponse(status_code=200, headers={"location": session_uri})]),
            )
            # Empty file rejected
            with self.assertRaises(UploadProviderError):
                p.initiate_session(job_id=1, total_bytes=0, chunk_size_bytes=YOUTUBE_CHUNK_ALIGNMENT_BYTES)
            # Non-aligned chunk_size_bytes rejected
            with self.assertRaises(UploadProviderError):
                p.initiate_session(job_id=1, total_bytes=500000, chunk_size_bytes=100000)

            # Valid 256KB initiation
            sess = p.initiate_session(job_id=1, total_bytes=400000, chunk_size_bytes=YOUTUBE_CHUNK_ALIGNMENT_BYTES)

            # Non-aligned non-final chunk rejected
            with self.assertRaises(UploadProviderError):
                p.upload_chunk(session_id=sess.session_id, chunk_data=b"X" * 100000, offset=0, total_bytes=400000)

            # Invalid byte range rejected
            with self.assertRaises(UploadProviderError):
                p.upload_chunk(session_id=sess.session_id, chunk_data=b"X" * 100, offset=400000, total_bytes=400000)

            # Malformed Range header in 308 rejected
            p_mal = RealYouTubeUploadProvider(
                channel_conn=self.channel,
                oauth_manager=self.oauth_mgr,
                http_transport=ScriptedTransport([HttpResponse(status_code=308, headers={"range": "bad-range"})]),
            )
            with self.assertRaises(UploadProviderError):
                p_mal.upload_chunk(
                    session_id=sess.session_id,
                    chunk_data=b"X" * YOUTUBE_CHUNK_ALIGNMENT_BYTES,
                    offset=0,
                    total_bytes=400000,
                )

    def test_end_to_end_mocked_acceptance_private_vs_public(self):
        project = ProductionProject.objects.create(title="Audit E2E Track", owner=self.op)
        video_path = Path(self.tmpdir.name) / "master.mp4"
        video_path.write_bytes(b"M" * 300000)
        thumb_path = Path(self.tmpdir.name) / "thumb.jpg"
        Image.new("RGB", (1280, 720), color=(20, 30, 40)).save(thumb_path)

        lyrics = LyricsVersion.objects.create(project=project, version_number=1, language="English", content="x", is_approved=True)
        mg = MusicGeneration.objects.create(project=project, lyrics_version=lyrics)
        sb = VideoStoryboard.objects.create(project=project, music_generation=mg)
        vg = VideoGeneration.objects.create(project=project, storyboard=sb, output_file_path=str(video_path), is_approved=True)
        thumb = Thumbnail.objects.create(project=project, file_path=str(thumb_path), width=1280, height=720, validation_passed=True)
        pkg = YouTubeReleasePackage.objects.create(
            project=project,
            video_generation=vg,
            video_master_path=str(video_path),
            video_master_metrics={"duration_seconds": 60.0},
            selected_thumbnail=thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            version_number=1,
            youtube_title="Audit E2E Title",
            description="Audit E2E Description",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="audit_op",
            published_authorized_by="audit_op",
        )

        # Prepare & confirm via Console API (private visibility)
        client = APIClient()
        client.force_authenticate(user=self.op)
        prep = client.post(
            "/api/v1/publishing/console/prepare/",
            {"release_package_id": pkg.pk, "channel_connection_id": self.channel.pk, "visibility": "private"},
            format="json",
        )
        self.assertEqual(prep.status_code, 201)
        job_id = prep.json()["job"]["id"]

        # Switch job to youtube_v3 for mocked real-provider acceptance
        job = PublishingJob.objects.get(pk=job_id)
        job.provider_mode = "youtube_v3"
        job.is_simulated = False
        job.chunk_size_bytes = YOUTUBE_CHUNK_ALIGNMENT_BYTES
        job.save(update_fields=["provider_mode", "is_simulated", "chunk_size_bytes"])

        with patch("studio.publishing_console_views.transaction.on_commit"):
            conf = client.post(
                f"/api/v1/publishing/console/{job_id}/confirm/",
                {"confirm_publish": True, "confirmation_note": "Audit sign-off"},
                format="json",
            )
            self.assertEqual(conf.status_code, 202)

        session_uri = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=e2e"
        scripted = ScriptedTransport(
            [
                HttpResponse(status_code=200, headers={"location": session_uri}),
                HttpResponse(status_code=308, headers={}),  # initial query_offset -> 0
                HttpResponse(status_code=308, headers={"range": "bytes=0-262143"}),  # chunk 1
                HttpResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps({"id": "yt_e2e_1", "status": {"uploadStatus": "uploaded"}}).encode("utf-8"),
                ),
                HttpResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps({"items": [{"processingDetails": {"processingStatus": "succeeded"}}]}).encode("utf-8"),
                ),
                HttpResponse(status_code=200, headers={}, body=b"{}"),  # thumbnails.set
                HttpResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps(
                        {
                            "items": [
                                {
                                    "id": "yt_e2e_1",
                                    "snippet": {"channelId": "UC_AUDIT_62", "publishedAt": "2026-12-18T12:00:00Z"},
                                    "status": {"uploadStatus": "processed", "privacyStatus": "private"},
                                }
                            ]
                        }
                    ).encode("utf-8"),
                ),
            ]
        )

        with (
            override_settings(
                CELERY_TASK_ALWAYS_EAGER=True,
                YOUTUBE_PUBLISHING_ENABLED=True,
                YOUTUBE_UPLOAD_PROVIDER="youtube_v3",
                YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key,
            ),
            self._assert_no_network(),
            patch("studio.publishing_tasks.get_upload_provider") as mock_get_prov,
        ):
            mock_get_prov.return_value = RealYouTubeUploadProvider(
                channel_conn=self.channel, oauth_manager=self.oauth_mgr, http_transport=scripted
            )
            publish_initiate_task.delay(job_id, actor="audit_op").get()
            publish_upload_chunks_task.delay(job_id, actor="audit_op").get()
            publish_verify_processing_task.delay(job_id, actor="audit_op").get()
            ver_res = publish_verify_publication_task.delay(job_id, actor="audit_op").get()

        self.assertTrue(ver_res["verified_externally"])
        job.refresh_from_db()
        pkg.refresh_from_db()
        self.assertEqual(job.publishing_status, PublishingJobStatus.PUBLISHED)
        self.assertEqual(YouTubeVideo.objects.filter(youtube_video_id="yt_e2e_1").count(), 1)
        # Private video must NOT mark ReleasePackageStatus as publicly PUBLISHED
        self.assertNotEqual(pkg.status, ReleasePackageStatus.PUBLISHED)
        self.assertGreaterEqual(PublishingJobEvent.objects.filter(job=job).count(), 4)
