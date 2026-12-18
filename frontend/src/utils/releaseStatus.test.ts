import { describe, expect, it } from 'vitest';
import { resolveReleaseDisplay } from './releaseStatus';

describe('resolveReleaseDisplay (Phase E.7.52)', () => {
  it('returns Approved for approved state', () => {
    const res = resolveReleaseDisplay('approved');
    expect(res.label).toBe('Approved');
    expect(res.verifiedExternally).toBe(false);
  });

  it('returns Publish Authorized — Pending Upload for publish_authorized state', () => {
    const res = resolveReleaseDisplay('publish_authorized', {
      effective_status: 'publish_authorized',
      display_label: 'Publish Authorized — Pending Upload',
      verified_externally: false,
      youtube_video_id: '',
      youtube_url: '',
      published_at: null,
      publishing_job_id: null,
      authorized_by: 'Sudipbera083',
      authorized_at: '2026-12-17T19:53:55Z',
    });
    expect(res.label).toBe('Publish Authorized — Pending Upload');
    expect(res.verifiedExternally).toBe(false);
  });

  it('returns Upload in Progress for uploading state', () => {
    const res = resolveReleaseDisplay('uploading');
    expect(res.label).toBe('Upload in Progress');
    expect(res.verifiedExternally).toBe(false);
  });

  it('returns Publication Status Unknown when status is published without verified YouTubeVideo evidence', () => {
    const res = resolveReleaseDisplay('published', {
      effective_status: 'publication_unknown',
      display_label: 'Publication Status Unknown',
      verified_externally: false,
      youtube_video_id: '',
      youtube_url: '',
      published_at: null,
      publishing_job_id: null,
      authorized_by: 'Sudipbera083',
      authorized_at: '2026-12-17T19:53:55Z',
    });
    expect(res.effectiveStatus).toBe('publication_unknown');
    expect(res.label).toBe('Publication Status Unknown');
    expect(res.verifiedExternally).toBe(false);
  });

  it('returns Published Externally only when verified_externally, youtube_video_id, and published_at are present', () => {
    const res = resolveReleaseDisplay('published', {
      effective_status: 'published',
      display_label: 'Published Externally',
      verified_externally: true,
      youtube_video_id: 'abc123XYZ',
      youtube_url: 'https://youtube.com/watch?v=abc123XYZ',
      published_at: '2026-12-18T00:00:00Z',
      publishing_job_id: null,
      authorized_by: 'Sudipbera083',
      authorized_at: '2026-12-17T19:53:55Z',
    });
    expect(res.effectiveStatus).toBe('published');
    expect(res.label).toBe('Published Externally');
    expect(res.verifiedExternally).toBe(true);
  });
});
