from __future__ import annotations

from datetime import timedelta
import json

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from ai_providers.base import ProviderUnavailableError
from ai_providers.youtube_oauth import (
    TokenEncryptionError,
    YouTubeOAuthManager,
    decrypt_token_value,
    encrypt_token_value,
)
from studio.models import (
    ExecutionStatus,
    PipelineState,
    ProductionProject,
    PublishingJob,
    PublishingJobStatus,
    ReleasePackageStatus,
    Thumbnail,
    YouTubeChannelConnection,
    YouTubeChannelStatus,
    YouTubeReleasePackage,
)
from studio.security import redact_sensitive_text


class PublishingFoundationPhaseE754Tests(APITestCase):
    def setUp(self):
        self.operator = User.objects.create_user(username="pf_op", password="pw", is_staff=True)
        self.user_a = User.objects.create_user(username="pf_user_a", password="pw", is_staff=False)
        self.user_b = User.objects.create_user(username="pf_user_b", password="pw", is_staff=False)

        self.project = ProductionProject.objects.create(
            owner=self.user_a,
            title="Foundation Test Track",
            language="English",
            target_genre="Ambient",
            current_state=PipelineState.VIDEO_GENERATION,
        )
        self.thumb = Thumbnail.objects.create(
            project=self.project,
            version_number=1,
            concept_name="Dawn",
            aspect_ratio="16:9",
            width=1280,
            height=720,
            validation_passed=True,
            is_selected=True,
            status=ExecutionStatus.COMPLETED,
        )
        self.pkg = YouTubeReleasePackage.objects.create(
            project=self.project,
            selected_thumbnail=self.thumb,
            status=ReleasePackageStatus.PUBLISH_AUTHORIZED,
            approved_by="pf_op",
            published_authorized_by="pf_op",
            readiness_score=100.0,
        )

    def test_encrypted_channel_tokens_isolation_and_rotation(self):
        key1 = Fernet.generate_key().decode("utf-8")
        key2 = Fernet.generate_key().decode("utf-8")
        mgr = YouTubeOAuthManager()

        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEY=key1):
            ch_a = YouTubeChannelConnection.objects.create(
                owner=self.user_a,
                channel_id="UC_CHANNEL_A",
                channel_title="Channel A",
            )
            ch_b = YouTubeChannelConnection.objects.create(
                owner=self.user_b,
                channel_id="UC_CHANNEL_B",
                channel_title="Channel B",
            )
            mgr.store_channel_tokens(
                ch_a,
                access_token="ya29.secret_access_a",
                refresh_token="1//secret_refresh_a",
                expires_at=timezone.now() + timedelta(hours=1),
                scopes=["https://www.googleapis.com/auth/youtube.upload"],
                connected_by="pf_user_a",
            )
            mgr.store_channel_tokens(
                ch_b,
                access_token="ya29.secret_access_b",
                refresh_token="1//secret_refresh_b",
                expires_at=timezone.now() + timedelta(hours=1),
            )

            # Never stored in plaintext
            ch_a.refresh_from_db()
            self.assertNotIn("ya29.secret_access_a", ch_a.encrypted_access_token)
            self.assertNotIn("1//secret_refresh_a", ch_a.encrypted_refresh_token)

            # Isolated decryption per channel
            tok_a = mgr.load_channel_tokens(ch_a)
            tok_b = mgr.load_channel_tokens(ch_b)
            self.assertEqual(tok_a["access_token"], "ya29.secret_access_a")
            self.assertEqual(tok_b["access_token"], "ya29.secret_access_b")

            # Disconnect wipes tokens & blocks load
            mgr.disconnect_channel_connection(ch_b)
            with self.assertRaises(ProviderUnavailableError):
                mgr.load_channel_tokens(ch_b)

        # Key rotation via MultiFernet (new primary key2, old key1)
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEYS=f"{key2},{key1}"):
            mgr.rotate_channel_tokens(ch_a)
            ch_a.refresh_from_db()
            self.assertEqual(ch_a.encryption_key_version, 2)

        # Decrypting with only key2 succeeds after rotation
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEY=key2, YOUTUBE_TOKEN_ENCRYPTION_KEYS=""):
            self.assertEqual(mgr.load_channel_tokens(ch_a)["access_token"], "ya29.secret_access_a")

        # Invalid key or corrupt ciphertext fails safely (never falls back to plaintext)
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEY="not-a-valid-fernet-key", YOUTUBE_TOKEN_ENCRYPTION_KEYS=""):
            with self.assertRaises(TokenEncryptionError):
                encrypt_token_value("ya29.test")
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEY=key2, YOUTUBE_TOKEN_ENCRYPTION_KEYS=""):
            with self.assertRaises(TokenEncryptionError):
                decrypt_token_value("corrupt-ciphertext")

    def test_token_redaction_and_api_channel_isolation(self):
        raw_log = "OAuth error access_token=ya29.secret123456789012345 refresh_token=1//refresh123456789012345"
        redacted = redact_sensitive_text(raw_log)
        self.assertNotIn("ya29.secret123456789012345", redacted)
        self.assertNotIn("1//refresh123456789012345", redacted)

        ch_a = YouTubeChannelConnection.objects.create(
            owner=self.user_a, channel_id="UC_A", channel_title="A", status=YouTubeChannelStatus.CONNECTED
        )
        key = Fernet.generate_key().decode("utf-8")
        with override_settings(YOUTUBE_TOKEN_ENCRYPTION_KEY=key):
            YouTubeOAuthManager().store_channel_tokens(
                ch_a, access_token="ya29.never_leak_me", refresh_token="1//never_leak_refresh"
            )
        ch_b = YouTubeChannelConnection.objects.create(
            owner=self.user_b, channel_id="UC_B", channel_title="B", status=YouTubeChannelStatus.CONNECTED
        )

        # User A cannot see User B's channel and API never leaks tokens
        self.client.force_authenticate(user=self.user_a)
        res = self.client.get("/api/v1/youtube/channels/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        body_str = json.dumps(res.json())
        self.assertIn("UC_A", body_str)
        self.assertNotIn("UC_B", body_str)
        self.assertNotIn("never_leak_me", body_str)
        self.assertNotIn("encrypted_access_token", body_str)

        # User A cannot disconnect User B's channel
        forb = self.client.post(f"/api/v1/youtube/channels/{ch_b.pk}/disconnect/")
        self.assertEqual(forb.status_code, status.HTTP_403_FORBIDDEN)

    def test_publishing_job_duplicate_active_prevention_and_boundary(self):
        ch = YouTubeChannelConnection.objects.create(
            owner=self.operator, channel_id="UC_OP", channel_title="Op", status=YouTubeChannelStatus.CONNECTED
        )
        PublishingJob.objects.create(
            project=self.project,
            release_package=self.pkg,
            channel_connection=ch,
            publishing_status=PublishingJobStatus.PENDING_CONFIRMATION,
            idempotency_key="idem-key-1",
            initiating_operator="pf_op",
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PublishingJob.objects.create(
                    project=self.project,
                    release_package=self.pkg,
                    channel_connection=ch,
                    publishing_status=PublishingJobStatus.QUEUED,
                    idempotency_key="idem-key-2",
                    initiating_operator="pf_op",
                )

        # Non-operator blocked from publishing boundary endpoints
        self.client.force_authenticate(user=self.user_a)
        nonop = self.client.post(
            f"/api/v1/projects/{self.project.pk}/publish/confirm/",
            {"channel_connection_id": ch.pk, "confirm_publish": True},
            format="json",
        )
        self.assertEqual(nonop.status_code, status.HTTP_403_FORBIDDEN)
