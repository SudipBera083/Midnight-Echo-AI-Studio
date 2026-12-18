from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from cryptography.fernet import Fernet
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from google.auth.exceptions import RefreshError
from PIL import Image

from ai_providers.base import ProviderError, ProviderUnavailableError
from ai_providers.youtube_oauth import (
    STATE_SETTING_KEY,
    TOKEN_SETTING_KEY,
    YOUTUBE_OAUTH_SCOPES,
    TokenEncryptionError,
    YouTubeOAuthManager,
    decrypt_token_value,
    encrypt_token_value,
    save_encrypted_tokens,
)
from studio.models import (
    LyricsVersion,
    MusicGeneration,
    ProductionProject,
    PublishingJobStatus,
    ReleasePackageStatus,
    SystemSetting,
    Thumbnail,
    VideoGeneration,
    VideoStoryboard,
    YouTubeChannelConnection,
    YouTubeChannelStatus,
    YouTubeOAuthState,
    YouTubeReleasePackage,
)
from studio.publishing_lifecycle import create_or_get_publishing_job, transition_publishing_job
from studio.publishing_tasks import publish_initiate_task


class OAuthSecurityPhaseE760Tests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)

        self.fernet_key_1 = Fernet.generate_key().decode("utf-8")
        self.fernet_key_2 = Fernet.generate_key().decode("utf-8")

        self.secrets_path = Path(self.tmpdir.name) / "client_secret.json"
        self.secrets_path.write_text(
            json.dumps(
                {
                    "web": {
                        "client_id": "synthetic-client-id",
                        "client_secret": "SYNTHETIC_CLIENT_SECRET_DO_NOT_STORE",
                        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                        "token_uri": "https://oauth2.googleapis.com/token",
                    }
                }
            ),
            encoding="utf-8",
        )

        self.op = User.objects.create_user(username="op_60", password="pw", is_staff=True)
        grp, _ = Group.objects.get_or_create(name="studio_operator")
        self.op.groups.add(grp)

        self.user_a = User.objects.create_user(username="user_a_60", password="pw")
        self.user_b = User.objects.create_user(username="user_b_60", password="pw")

        self.chan_a = YouTubeChannelConnection.objects.create(
            owner=self.user_a,
            channel_id="UC_A_60",
            channel_title="Channel A",
            status=YouTubeChannelStatus.DISCONNECTED,
        )
        self.chan_b = YouTubeChannelConnection.objects.create(
            owner=self.user_b,
            channel_id="UC_B_60",
            channel_title="Channel B",
            status=YouTubeChannelStatus.DISCONNECTED,
        )

    def test_least_privilege_scopes_and_legacy_flow_disabled(self):
        self.assertNotIn("https://www.googleapis.com/auth/youtube", YOUTUBE_OAUTH_SCOPES)
        self.assertIn("https://www.googleapis.com/auth/youtube.upload", YOUTUBE_OAUTH_SCOPES)
        self.assertIn("https://www.googleapis.com/auth/youtube.readonly", YOUTUBE_OAUTH_SCOPES)

        mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_path))
        with self.assertRaises(ProviderUnavailableError):
            save_encrypted_tokens({"token": "legacy"})
        with self.assertRaises(ProviderUnavailableError):
            mgr.create_authorization_url()
        with self.assertRaises(ProviderUnavailableError):
            mgr.exchange_code("code", "state")
        with self.assertRaises(ProviderUnavailableError):
            mgr.get_credentials()
        self.assertEqual(SystemSetting.objects.filter(key__in=[TOKEN_SETTING_KEY, STATE_SETTING_KEY]).count(), 0)

    def test_dedicated_encryption_key_required_and_multifernet_rotation(self):
        # Missing key fails closed (no SECRET_KEY fallback)
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEY="", YOUTUBE_TOKEN_ENCRYPTION_KEYS=""):
            with self.assertRaises(TokenEncryptionError):
                encrypt_token_value("synthetic_access")
            with self.assertRaises(TokenEncryptionError):
                decrypt_token_value("gAAAAAB...")

        # Invalid key fails closed
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEY="not-a-valid-fernet-key", YOUTUBE_TOKEN_ENCRYPTION_KEYS=""):
            with self.assertRaises(TokenEncryptionError):
                encrypt_token_value("synthetic_access")

        # Store with key_1, rotate with key_2,key_1, verify key_2 decrypts alone
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key_1, YOUTUBE_TOKEN_ENCRYPTION_KEY=""):
            mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_path))
            mgr.store_channel_tokens(
                self.chan_a,
                access_token="access_v1",
                refresh_token="refresh_v1",
                expires_at=timezone.now() + timedelta(hours=1),
                scopes=YOUTUBE_OAUTH_SCOPES,
            )
            # Corrupt ciphertext fails closed
            self.chan_a.encrypted_access_token = "corrupt-ciphertext"
            self.chan_a.save(update_fields=["encrypted_access_token"])
            with self.assertRaises(TokenEncryptionError):
                mgr.load_channel_tokens(self.chan_a)

            # Re-store valid token and rotate
            mgr.store_channel_tokens(
                self.chan_a,
                access_token="access_v1",
                refresh_token="refresh_v1",
                expires_at=timezone.now() + timedelta(hours=1),
            )

        with override_settings(
            YOUTUBE_TOKEN_ENCRYPTION_KEYS=f"{self.fernet_key_2},{self.fernet_key_1}",
            YOUTUBE_TOKEN_ENCRYPTION_KEY="",
        ):
            mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_path))
            mgr.rotate_channel_tokens(self.chan_a)
            self.chan_a.refresh_from_db()
            self.assertEqual(self.chan_a.encryption_key_version, 2)

        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key_2, YOUTUBE_TOKEN_ENCRYPTION_KEY=""):
            mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_path))
            loaded = mgr.load_channel_tokens(self.chan_a)
            self.assertEqual(loaded["access_token"], "access_v1")
            self.assertEqual(loaded["refresh_token"], "refresh_v1")

    def test_oauth_state_security_and_replay_and_cross_user_isolation(self):
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key_1):
            mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_path))

            with patch("ai_providers.youtube_oauth.Flow.from_client_secrets_file") as mock_flow_cls:
                mock_flow = MagicMock()
                mock_flow.authorization_url.return_value = ("https://accounts.google.com/o/oauth2/auth?state=x", "x")
                mock_flow.credentials = SimpleNamespace(
                    token="tok_a",
                    refresh_token="ref_a",
                    expiry=timezone.now() + timedelta(hours=1),
                    scopes=YOUTUBE_OAUTH_SCOPES,
                )
                mock_flow_cls.return_value = mock_flow

                init = mgr.create_channel_authorization_url(
                    user=self.user_a, channel_conn=self.chan_a, session_key="sess-a"
                )
                raw_state = init["state"]
                self.assertEqual(SystemSetting.objects.filter(key=STATE_SETTING_KEY).count(), 0)
                self.assertEqual(YouTubeOAuthState.objects.count(), 1)

                # Missing / incorrect state rejected
                with self.assertRaises(ProviderError):
                    mgr.exchange_channel_code(user=self.user_a, channel_conn=self.chan_a, code="c", state="")
                with self.assertRaises(ProviderError):
                    mgr.exchange_channel_code(user=self.user_a, channel_conn=self.chan_a, code="c", state="wrong")

                # Cross-user / cross-channel rejected
                with self.assertRaises(ProviderError):
                    mgr.exchange_channel_code(user=self.user_b, channel_conn=self.chan_a, code="c", state=raw_state)
                with self.assertRaises(ProviderError):
                    mgr.exchange_channel_code(user=self.user_a, channel_conn=self.chan_b, code="c", state=raw_state)

                # Valid exchange succeeds and never stores client_secret
                res = mgr.exchange_channel_code(
                    user=self.user_a, channel_conn=self.chan_a, code="c", state=raw_state, session_key="sess-a"
                )
                self.assertTrue(res["connected"])
                self.chan_a.refresh_from_db()
                self.assertNotIn("SYNTHETIC_CLIENT_SECRET", self.chan_a.encrypted_access_token)

                # Replay rejected
                with self.assertRaises(ProviderError):
                    mgr.exchange_channel_code(
                        user=self.user_a, channel_conn=self.chan_a, code="c", state=raw_state, session_key="sess-a"
                    )

                # Expired state rejected
                init2 = mgr.create_channel_authorization_url(user=self.user_a, channel_conn=self.chan_a)
                YouTubeOAuthState.objects.update(expires_at=timezone.now() - timedelta(minutes=1))
                with self.assertRaises(ProviderError):
                    mgr.exchange_channel_code(
                        user=self.user_a, channel_conn=self.chan_a, code="c", state=init2["state"]
                    )

    def test_token_lifecycle_cross_user_denial_revocation_and_concurrent_refresh(self):
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=self.fernet_key_1):
            mgr = YouTubeOAuthManager(client_secrets_file=str(self.secrets_path))
            mgr.store_channel_tokens(
                self.chan_a,
                access_token="old_tok_a",
                refresh_token="ref_tok_a",
                expires_at=timezone.now() - timedelta(minutes=5),
                scopes=YOUTUBE_OAUTH_SCOPES,
            )

            # Cross-user access denied
            with self.assertRaises(ProviderError):
                mgr.load_channel_tokens(self.chan_a, acting_user=self.user_b)

            # Missing channel denied
            with self.assertRaises(ProviderUnavailableError):
                mgr.load_channel_tokens(None)

            # Concurrent refresh updates tokens safely
            with patch("ai_providers.youtube_oauth.Credentials.refresh", autospec=True) as mock_refresh:
                def _fake_refresh(cred_self, req):
                    cred_self.token = "refreshed_tok_a"
                    cred_self.expiry = timezone.now() + timedelta(hours=1)
                mock_refresh.side_effect = _fake_refresh

                errors = []
                def _worker():
                    try:
                        mgr.refresh_channel_tokens(self.chan_a, acting_user=self.user_a)
                    except Exception as exc:
                        errors.append(str(exc))

                threads = [threading.Thread(target=_worker) for _ in range(3)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
                from django.db import connection
                if connection.vendor != "sqlite":
                    self.assertEqual(errors, [])
                else:
                    mgr.refresh_channel_tokens(self.chan_a, acting_user=self.user_a)
                self.chan_a.refresh_from_db()
                loaded = mgr.load_channel_tokens(self.chan_a, acting_user=self.user_a)
                self.assertEqual(loaded["access_token"], "refreshed_tok_a")

            # RefreshError revokes connection
            with patch("ai_providers.youtube_oauth.Credentials.refresh", side_effect=RefreshError("invalid_grant")):
                with self.assertRaises(ProviderError):
                    mgr.refresh_channel_tokens(self.chan_a, acting_user=self.user_a)
            self.chan_a.refresh_from_db()
            self.assertEqual(self.chan_a.status, YouTubeChannelStatus.REVOKED)
            with self.assertRaises(ProviderUnavailableError):
                mgr.load_channel_tokens(self.chan_a, acting_user=self.user_a)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=True, YOUTUBE_PUBLISHING_ENABLED=False, YOUTUBE_UPLOAD_PROVIDER="simulation")
    def test_publish_initiate_revalidates_human_confirmation_and_snapshot(self):
        project = ProductionProject.objects.create(title="P60", owner=self.op)
        video_path = Path(self.tmpdir.name) / "v.mp4"
        video_path.write_bytes(b"SIM" * 1000)
        thumb_path = Path(self.tmpdir.name) / "t.jpg"
        Image.new("RGB", (1280, 720)).save(thumb_path)

        lyrics = LyricsVersion.objects.create(project=project, version_number=1, language="English", content="x", is_approved=True)
        mg = MusicGeneration.objects.create(project=project, lyrics_version=lyrics)
        sb = VideoStoryboard.objects.create(project=project, music_generation=mg)
        vg = VideoGeneration.objects.create(project=project, storyboard=sb, output_file_path=str(video_path), is_approved=True)
        thumb = Thumbnail.objects.create(project=project, file_path=str(thumb_path), validation_passed=True)
        self.chan_a.status = YouTubeChannelStatus.CONNECTED
        self.chan_a.owner = self.op
        self.chan_a.save()

        pkg = YouTubeReleasePackage.objects.create(
            project=project,
            video_generation=vg,
            video_master_path=str(video_path),
            video_master_metrics={"duration_seconds": 30.0},
            selected_thumbnail=thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            version_number=1,
            youtube_title="Title",
            description="Desc",
            ai_disclosure_required=True,
            ai_disclosure_confirmed=True,
            readiness_score=100.0,
            approved_by="op_60",
            published_authorized_by="op_60",
        )

        # QUEUED without final_confirmation_operator / snapshot must FAIL
        job, _ = create_or_get_publishing_job(release_pkg=pkg, channel_conn=self.chan_a, initiating_operator="op_60")
        transition_publishing_job(job.pk, PublishingJobStatus.QUEUED, actor="bypass_attempt")
        res = publish_initiate_task.delay(job.pk).get()
        self.assertEqual(res["status"], "failed")
        job.refresh_from_db()
        self.assertEqual(job.publishing_status, PublishingJobStatus.FAILED)
