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

from ai_providers.youtube_oauth import YOUTUBE_OAUTH_SCOPES, YouTubeOAuthManager
from ai_providers.youtube_upload_provider import (
    BaseHttpTransport,
    HttpResponse,
    RealYouTubeUploadProvider,
    SimulatedYouTubeUploadProvider,
    UploadErrorClassification,
    UploadProviderError,
    get_upload_provider,
    validate_google_https_url,
)
from studio.models import (
    ProductionProject,
    YouTubeChannelConnection,
    YouTubeChannelStatus,
)


class FakeHttpTransport(BaseHttpTransport):
    """Deterministic in-memory HTTP transport mock; never touches the network."""

    def __init__(self, responses: list[HttpResponse]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def request(self, method, url, *, headers=None, data=None, params=None, timeout=30):
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers or {}),
                "data": data,
                "params": params,
            }
        )
        if not self.responses:
            raise AssertionError(f"Unexpected HTTP call: {method} {url}")
        return self.responses.pop(0)


class RealYouTubeUploadProviderTests(TransactionTestCase):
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
                        "client_id": "test-client-id",
                        "client_secret": "test-client-secret",
                        "token_uri": "https://oauth2.googleapis.com/token",
                    }
                }
            ),
            encoding="utf-8",
        )

        self.user = User.objects.create_user(username="real_op", password="pw", is_staff=True)
        grp, _ = Group.objects.get_or_create(name="studio_operator")
        self.user.groups.add(grp)

        self.channel = YouTubeChannelConnection.objects.create(
            owner=self.user,
            channel_id="UC_REAL_MOCK",
            channel_title="Mock Real Channel",
            status=YouTubeChannelStatus.CONNECTED,
        )
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key):
            self.oauth_mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_path))
            self.oauth_mgr.store_channel_tokens(
                self.channel,
                access_token="mock_access_token",
                refresh_token="mock_refresh_token",
                expires_at=timezone.now() + timedelta(hours=1),
                scopes=YOUTUBE_OAUTH_SCOPES,
            )

        self.thumb_path = Path(self.tmpdir.name) / "thumb.jpg"
        Image.new("RGB", (1280, 720), color=(20, 40, 80)).save(self.thumb_path)

    def test_provider_selection_and_https_hostname_validation(self):
        with override_settings(YOUTUBE_PUBLISHING_ENABLED=False, YOUTUBE_UPLOAD_PROVIDER="simulation"):
            sim = get_upload_provider()
            self.assertIsInstance(sim, SimulatedYouTubeUploadProvider)
            with self.assertRaises(UploadProviderError):
                get_upload_provider("youtube_v3", channel_conn=self.channel)
            with self.assertRaises(UploadProviderError):
                get_upload_provider("unknown_provider", channel_conn=self.channel)

        with override_settings(YOUTUBE_PUBLISHING_ENABLED=True, YOUTUBE_UPLOAD_PROVIDER="youtube_v3"):
            real = get_upload_provider(channel_conn=self.channel, oauth_manager=self.oauth_mgr)
            self.assertIsInstance(real, RealYouTubeUploadProvider)

        # Reject non-HTTPS or untrusted hostnames
        with self.assertRaises(UploadProviderError):
            validate_google_https_url("http://www.googleapis.com/upload/youtube/v3/videos")
        with self.assertRaises(UploadProviderError):
            validate_google_https_url("https://evil.example.com/upload")

    def test_resumable_upload_initiation_chunks_308_completion_and_no_real_network(self):
        session_uri = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=abc123"
        transport = FakeHttpTransport(
            [
                # 1. Initiate session
                HttpResponse(status_code=200, headers={"location": session_uri}),
                # 2. Chunk 1 -> 308 partial (262144 of 300000 bytes)
                HttpResponse(status_code=308, headers={"range": "bytes=0-262143"}),
                # 3. Query offset -> 308 (262144)
                HttpResponse(status_code=308, headers={"range": "bytes=0-262143"}),
                # 4. Chunk 2 -> 200 OK with video ID
                HttpResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps(
                        {"id": "yt_vid_999", "snippet": {"channelId": "UC_REAL_MOCK"}, "status": {"uploadStatus": "uploaded"}}
                    ).encode("utf-8"),
                ),
                # 5. Processing status -> succeeded
                HttpResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps({"items": [{"processingDetails": {"processingStatus": "succeeded"}}]}).encode("utf-8"),
                ),
                # 6. Thumbnail upload -> 200 OK
                HttpResponse(status_code=200, headers={}, body=b"{}"),
                # 7. Publication verification -> videos.list
                HttpResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps(
                        {
                            "items": [
                                {
                                    "id": "yt_vid_999",
                                    "snippet": {"channelId": "UC_REAL_MOCK", "publishedAt": "2026-12-18T12:00:00Z"},
                                    "status": {"uploadStatus": "processed", "privacyStatus": "unlisted"},
                                }
                            ]
                        }
                    ).encode("utf-8"),
                ),
            ]
        )

        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key):
            with patch("requests.request", side_effect=AssertionError("Real network call prohibited!")):
                provider = RealYouTubeUploadProvider(
                    channel_conn=self.channel, oauth_manager=self.oauth_mgr, http_transport=transport
                )
                sess = provider.initiate_session(
                    job_id=101,
                    total_bytes=300000,
                    chunk_size_bytes=262144,
                    metadata={
                        "metadata": {"youtube_title": "Real Mock Title", "description": "Desc", "tags": ["ambient"]},
                        "privacy_status": "unlisted",
                        "ai_disclosure_required": True,
                        "ai_disclosure_confirmed": True,
                    },
                )
                self.assertEqual(sess.upload_uri, session_uri)
                init_body = json.loads(transport.calls[0]["data"].decode("utf-8"))
                self.assertTrue(init_body["status"]["containsSyntheticMedia"])
                self.assertEqual(transport.calls[0]["headers"]["X-Upload-Content-Length"], "300000")

                p1 = provider.upload_chunk(session_id=sess.session_id, chunk_data=b"A" * 262144, offset=0, total_bytes=300000)
                self.assertEqual(p1.offset, 262144)
                self.assertEqual(provider.query_offset(sess.session_id), 262144)

                p2 = provider.upload_chunk(session_id=sess.session_id, chunk_data=b"B" * (300000 - 262144), offset=262144, total_bytes=300000)
                self.assertTrue(p2.completed)

                res = provider.finalize_upload(sess.session_id)
                self.assertEqual(res.external_video_id, "yt_vid_999")
                self.assertFalse(res.verified_externally)  # Never verified by upload response alone

                proc = provider.get_processing_status(sess.session_id)
                self.assertEqual(proc.state, "PROCESSING_COMPLETE")

                provider.upload_thumbnail(video_id="yt_vid_999", thumbnail_path=str(self.thumb_path))
                ver = provider.verify_publication(video_id="yt_vid_999", expected_privacy="unlisted")
                self.assertTrue(ver["verified_externally"])
                self.assertEqual(ver["youtube_video_id"], "yt_vid_999")

    def test_error_classification_and_single_401_refresh(self):
        session_uri = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=err1"
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key):
            # 401 -> refresh once -> succeeds
            transport_401 = FakeHttpTransport(
                [
                    HttpResponse(status_code=401, headers={}, body=b'{"error":{"message":"Expired"}}'),
                    HttpResponse(status_code=200, headers={"location": session_uri}),
                ]
            )
            with patch.object(
                self.oauth_mgr, "refresh_channel_tokens", return_value={"access_token": "new_tok"}
            ) as mock_ref:
                p = RealYouTubeUploadProvider(
                    channel_conn=self.channel, oauth_manager=self.oauth_mgr, http_transport=transport_401
                )
                sess = p.initiate_session(job_id=1, total_bytes=100, chunk_size_bytes=262144, metadata={})
                self.assertEqual(sess.upload_uri, session_uri)
                mock_ref.assert_called_once()

            # Error classification matrix checks
            cases = [
                (400, b'{"error":{"message":"Bad metadata"}}', UploadErrorClassification.NON_RETRYABLE),
                (403, b'{"error":{"message":"Quota","errors":[{"reason":"quotaExceeded"}]}}', UploadErrorClassification.QUOTA_EXCEEDED),
                (403, b'{"error":{"message":"Forbidden","errors":[{"reason":"forbidden"}]}}', UploadErrorClassification.PERMISSION_DENIED),
                (404, b'{"error":{"message":"Expired"}}', UploadErrorClassification.RETRYABLE),
                (429, b'{"error":{"message":"Rate limit"}}', UploadErrorClassification.RETRYABLE),
                (500, b'{"error":{"message":"Server err"}}', UploadErrorClassification.RETRYABLE),
                (503, b'{"error":{"message":"Unavailable"}}', UploadErrorClassification.RETRYABLE),
            ]
            for code, body, expected_cls in cases:
                t = FakeHttpTransport([HttpResponse(status_code=code, headers={"retry-after": "30"}, body=body)])
                p = RealYouTubeUploadProvider(
                    channel_conn=self.channel, oauth_manager=self.oauth_mgr, http_transport=t
                )
                with self.assertRaises(UploadProviderError) as ctx:
                    p.initiate_session(job_id=1, total_bytes=100, chunk_size_bytes=262144, metadata={})
                self.assertEqual(ctx.exception.classification, expected_cls)

    def test_publication_verification_rejects_wrong_channel_and_missing_evidence(self):
        transport = FakeHttpTransport(
            [
                HttpResponse(
                    status_code=200,
                    headers={},
                    body=json.dumps(
                        {
                            "items": [
                                {
                                    "id": "vid_other",
                                    "snippet": {"channelId": "UC_WRONG_CHANNEL", "publishedAt": "2026-12-18T12:00:00Z"},
                                    "status": {"uploadStatus": "processed", "privacyStatus": "public"},
                                }
                            ]
                        }
                    ).encode("utf-8"),
                )
            ]
        )
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key):
            p = RealYouTubeUploadProvider(
                channel_conn=self.channel, oauth_manager=self.oauth_mgr, http_transport=transport
            )
            ver = p.verify_publication(video_id="vid_other", expected_privacy="public")
            self.assertFalse(ver["verified_externally"])
            self.assertIn("different YouTube channel", ver["reason"])
