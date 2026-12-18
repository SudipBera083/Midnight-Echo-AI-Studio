# YouTube Real Upload Provider Design (Phase E.7.61)

- **Class**: `RealYouTubeUploadProvider(BaseYouTubeUploadProvider)` in [youtube_upload_provider.py](file:///C:/Users/sudip/Desktop/youtube/codebase/core/ai_providers/youtube_upload_provider.py).
- **Transport Isolation**: `BaseHttpTransport` injectable interface; `RequestsHttpTransport` enforces HTTPS, `ALLOWED_GOOGLE_API_HOSTS`, and `allow_redirects=False`.
- **Channel Isolation**: Bound to one `YouTubeChannelConnection` via `YouTubeOAuthManager.get_channel_credentials()`.
- **Provider Factory**: `get_upload_provider()` defaults to `"simulation"`, blocks non-simulation when `YOUTUBE_PUBLISHING_ENABLED=False`, and never falls back automatically.
