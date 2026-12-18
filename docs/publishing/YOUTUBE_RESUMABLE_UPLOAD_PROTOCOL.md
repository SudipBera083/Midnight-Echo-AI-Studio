# YouTube Resumable Upload Protocol (Phase E.7.61)

1. **Initiation**: `POST https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status` with `Authorization: Bearer`, `X-Upload-Content-Length`, `X-Upload-Content-Type`, and immutable `confirmation_snapshot` metadata (`snippet`, `status`, `containsSyntheticMedia`). Validates HTTPS `Location` header on allowed Google host.
2. **Chunk Upload**: `PUT <session_uri>` with `Content-Length` and `Content-Range: bytes <start>-<end>/<total>`.
3. **Intermediate `308 Resume Incomplete`**: Parses `Range: bytes=0-<last>` and persists server-confirmed offset.
4. **Offset Query**: `PUT <session_uri>` with `Content-Range: bytes */<total>` reconciles authoritative server offset.
5. **Completion (`200`/`201`)**: Persists `external_video_id` in `PROCESSING` state; never sets `PUBLISHED` without explicit `verify_publication()`.
