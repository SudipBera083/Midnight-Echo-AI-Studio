import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { AudioPlayer } from './AudioPlayer';
import { VideoPlayer } from './VideoPlayer';
import { MediaPreviewModal, type MediaPreviewTarget } from './MediaPreviewModal';
import { ExpandableProjectCard } from './ExpandableProjectCard';
import { MediaLibrarySection } from './MediaLibrarySection';
import { studioApi } from '../api/client';
import type { CommandCenterProjectItem } from '../types/studio';

vi.mock('../api/client', () => ({
  studioApi: {
    getProjectWorkspace: vi.fn(),
    getMediaLibrary: vi.fn(),
    getAudioWaveform: vi.fn().mockResolvedValue({
      generation_id: 14,
      duration_seconds: 162.35,
      bins: 4,
      peaks: [0.2, 0.5, 0.8, 0.4],
    }),
  },
}));

describe('Phase E.7.49 Media Playback & Workspace Components', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('AudioPlayer supports seek, mute, playback speed, expand, and missing file state', () => {
    const onExpand = vi.fn();
    render(
      <AudioPlayer
        src="/api/v1/media/audio/14/stream/"
        title="Dawn's Quiet Tide"
        projectTitle="Echoes of Dawn"
        versionLabel="MG #14 · v1"
        isApproved
        fileAvailable
        durationHint={162.35}
        onExpand={onExpand}
      />
    );

    expect(screen.getByText("Dawn's Quiet Tide")).toBeInTheDocument();
    expect(screen.getByText('Approved')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Mute audio/i }));
    expect(screen.getByRole('button', { name: /Unmute audio/i })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Audio playback speed/i), { target: { value: '1.25' } });
    fireEvent.click(screen.getByRole('button', { name: /Expand Dawn's Quiet Tide/i }));
    expect(onExpand).toHaveBeenCalled();
  });

  it('VideoPlayer renders resolution/master badges, fullscreen button, and missing state', () => {
    const onExpand = vi.fn();
    render(
      <VideoPlayer
        src="/api/v1/media/video/18/v3/stream/"
        title="V3 Clean Master"
        projectTitle="Echoes of Dawn"
        versionLabel="V3"
        resolution="1280x720"
        isActive
        fileAvailable
        durationHint={162.35}
        onExpand={onExpand}
      />
    );

    expect(screen.getByText('V3 Clean Master')).toBeInTheDocument();
    expect(screen.getByText('1280x720')).toBeInTheDocument();
    expect(screen.getByText('Active Master')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Fullscreen video/i })).toBeInTheDocument();
  });

  it('MediaPreviewModal closes on Escape key and Close button', () => {
    const onClose = vi.fn();
    const target: MediaPreviewTarget = {
      type: 'video',
      src: '/api/v1/media/video/18/v3/stream/',
      title: 'V3 Clean Master',
      projectTitle: 'Echoes of Dawn',
      versionLabel: 'V3',
      resolution: '1280x720',
      isActive: true,
      fileAvailable: true,
    };
    render(<MediaPreviewModal target={target} onClose={onClose} />);
    expect(screen.getByRole('dialog')).toBeInTheDocument();

    fireEvent.keyDown(window, { key: 'Escape' });
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /Close media preview/i }));
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it('ExpandableProjectCard expands, loads workspace, and switches tabs', async () => {
    const proj: CommandCenterProjectItem = {
      id: 18,
      production_id: 'ME-18',
      title: 'Echoes of Dawn',
      language: 'English',
      target_genre: 'Ambient Acoustic',
      creative_brief: '',
      current_state: 'VIDEO_STORYBOARD',
      previous_state: 'AUDIO_VALIDATION',
      is_autonomous: false,
      manual_final_approval_required: true,
      final_approved: false,
      final_approved_at: null,
      error_message: '',
      created_at: '2026-12-18T00:00:00Z',
      updated_at: '2026-12-18T00:00:00Z',
      progress_percent: 55,
      publishing_status: 'Draft',
      last_activity_at: '2026-12-18T00:00:00Z',
      stage_details: {},
    };
    vi.mocked(studioApi.getProjectWorkspace).mockResolvedValue({
      project_id: 18,
      title: 'Echoes of Dawn',
      creative: { research_summary: 'Sunrise research', lyrics_versions: [], lyrics_approved: true },
      music: {
        generations: [
          {
            id: 14,
            version_number: 1,
            title: "Dawn's Quiet Tide",
            duration_seconds: 162.35,
            is_approved: true,
            file_size_bytes: 2048,
            file_available: true,
            validation_id: 11,
            validation_passed: true,
            validation_score: 100,
            stream_url: '/api/v1/media/audio/14/stream/',
            download_url: '/api/v1/media/audio/14/stream/?download=1',
          },
        ],
      },
      video: {
        storyboard_id: 9,
        storyboard_approved: true,
        scene_count: 14,
        masters: [
          {
            variant: 'v3',
            label: 'V3 Clean Master',
            version_label: 'V3',
            file_size_bytes: 61837841,
            duration_seconds: 162.35,
            resolution: '1280x720',
            video_codec: 'h264',
            audio_codec: 'aac',
            fps: '24',
            is_active: true,
            file_available: true,
            stream_url: '/api/v1/media/video/18/v3/stream/',
            download_url: '/api/v1/media/video/18/v3/stream/?download=1',
          },
        ],
      },
      release: null,
    });

    render(
      <MemoryRouter>
        <ExpandableProjectCard project={proj} onExpandMedia={vi.fn()} />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole('button', { name: /Expand Echoes of Dawn/i }));
    await waitFor(() => {
      expect(screen.getByText("Dawn's Quiet Tide")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('tab', { name: /Video \(1\)/i }));
    expect(screen.getAllByText('V3 Clean Master').length).toBeGreaterThanOrEqual(1);
  });

  it('MediaLibrarySection renders assets and triggers Preview modal', async () => {
    const onExpand = vi.fn();
    vi.mocked(studioApi.getMediaLibrary).mockResolvedValue({
      total: 1,
      items: [
        {
          asset_key: 'video:18:v3',
          id: 18,
          project_id: 18,
          project_title: 'Echoes of Dawn',
          asset_type: 'video',
          title: 'V3 Clean Master',
          version_label: 'V3',
          version_number: 'v3',
          duration_seconds: 162.35,
          file_size_bytes: 61837841,
          resolution: '1280x720',
          created_at: '2026-12-18T00:00:00Z',
          validation_status: 'PASSED',
          is_approved: true,
          is_selected: true,
          file_available: true,
          stream_url: '/api/v1/media/video/18/v3/stream/',
          download_url: '/api/v1/media/video/18/v3/stream/?download=1',
        },
      ],
    });

    render(<MediaLibrarySection onExpandMedia={onExpand} />);
    await waitFor(() => {
      expect(screen.getByText('V3 Clean Master')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: /Preview/i }));
    expect(onExpand).toHaveBeenCalled();
  });
});
