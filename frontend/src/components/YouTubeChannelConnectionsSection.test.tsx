import { render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { YouTubeChannelConnectionsSection } from './YouTubeChannelConnectionsSection';
import { studioApi } from '../api/client';

vi.mock('../api/client', () => ({
  studioApi: {
    getYouTubeChannels: vi.fn(),
  },
}));

describe('YouTubeChannelConnectionsSection (Phase E.7.54)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders disconnected and unconfigured state without false connected state', async () => {
    vi.mocked(studioApi.getYouTubeChannels).mockResolvedValue({
      channels: [],
      oauth_configured: false,
      required_scopes: ['https://www.googleapis.com/auth/youtube.upload'],
      publishing_enabled: false,
    });

    render(<YouTubeChannelConnectionsSection />);
    await waitFor(() => {
      expect(screen.getByText(/Disconnected — No Verified Channel/i)).toBeInTheDocument();
      expect(screen.getByText(/Not Configured in Staging/i)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: /Connect YouTube Channel/i })).toBeDisabled();
    });
  });

  it('renders connected and expired channel states accurately', async () => {
    vi.mocked(studioApi.getYouTubeChannels).mockResolvedValue({
      channels: [
        {
          id: 1,
          owner: 1,
          channel_id: 'UC_LIVE_1',
          channel_title: 'Midnight Echo Audio',
          channel_handle: '@midnightecho',
          status: 'connected',
          scopes: ['https://www.googleapis.com/auth/youtube.upload'],
          token_expires_at: '2026-12-20T00:00:00Z',
          token_expired: false,
          has_refresh_token: true,
          encryption_key_version: 1,
          last_verified_at: '2026-12-18T00:00:00Z',
          disconnected_at: null,
          revoked_at: null,
          connected_by: 'Sudipbera083',
          created_at: '2026-12-18T00:00:00Z',
          updated_at: '2026-12-18T00:00:00Z',
        },
        {
          id: 2,
          owner: 1,
          channel_id: 'UC_EXP_2',
          channel_title: 'Backup Channel',
          channel_handle: '',
          status: 'connected',
          scopes: [],
          token_expires_at: '2026-12-01T00:00:00Z',
          token_expired: true,
          has_refresh_token: false,
          encryption_key_version: 1,
          last_verified_at: null,
          disconnected_at: null,
          revoked_at: null,
          connected_by: 'Sudipbera083',
          created_at: '2026-12-01T00:00:00Z',
          updated_at: '2026-12-01T00:00:00Z',
        },
      ],
      oauth_configured: true,
      required_scopes: ['https://www.googleapis.com/auth/youtube.upload'],
      publishing_enabled: false,
    });

    render(<YouTubeChannelConnectionsSection />);
    await waitFor(() => {
      expect(screen.getByText(/Connected \(1\)/i)).toBeInTheDocument();
      expect(screen.getByText(/Midnight Echo Audio/i)).toBeInTheDocument();
      expect(screen.getByText(/Token Expired/i)).toBeInTheDocument();
      expect(screen.getByText(/Client Secrets Configured/i)).toBeInTheDocument();
    });
  });
});
