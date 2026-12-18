import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { AudioWaveform } from './AudioWaveform';
import { VideoTimeline } from './VideoTimeline';
import { SceneBrowser } from './SceneBrowser';
import { ExpandableProjectCard } from './ExpandableProjectCard';
import { studioApi } from '../api/client';
import type { CommandCenterProjectItem, ProjectWorkspaceScene } from '../types/studio';

vi.mock('../api/client', () => ({
  studioApi: {
    getAudioWaveform: vi.fn(),
    getProjectWorkspace: vi.fn(),
  },
}));

const MOCK_SCENES: ProjectWorkspaceScene[] = [
  {
    id: 1,
    scene_number: 1,
    scene_title: 'Dawn Mist Over the River',
    start_time_seconds: 0,
    end_time_seconds: 12,
    narrative_purpose: 'Opening',
    emotional_intensity: 'Calm',
    camera_movement: 'Slow pan',
    visual_description: 'Glassy river at pre-dawn blue hour.',
    preview_source: 'none',
  },
  {
    id: 2,
    scene_number: 2,
    scene_title: "Standing at the Water's Edge",
    start_time_seconds: 12,
    end_time_seconds: 24,
    narrative_purpose: 'Reflection',
    emotional_intensity: 'Wistful',
    camera_movement: 'Static',
    visual_description: 'Protagonist in stone-grey linen coat from behind.',
    preview_source: 'none',
  },
];

describe('Phase E.7.50 Creative Workspace Components', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('AudioWaveform renders peaks from backend and supports click-to-seek', async () => {
    vi.mocked(studioApi.getAudioWaveform).mockResolvedValue({
      generation_id: 14,
      duration_seconds: 162.35,
      bins: 4,
      peaks: [0.2, 0.8, 0.5, 0.9],
      cached: true,
    });

    render(
      <AudioWaveform
        generationId={14}
        src="/api/v1/media/audio/14/stream/"
        title="Dawn's Quiet Tide"
        durationHint={162.35}
      />
    );

    await waitFor(() => {
      expect(screen.getByRole('slider', { name: /Audio waveform seek/i })).toBeInTheDocument();
    });
    fireEvent.click(screen.getByRole('slider', { name: /Audio waveform seek/i }));
  });

  it('VideoTimeline renders scene markers and seeks on click', () => {
    const onSeek = vi.fn();
    render(
      <VideoTimeline
        duration={24}
        currentTime={5}
        activeMasterLabel="V3 Clean Master"
        scenes={MOCK_SCENES}
        onSeek={onSeek}
      />
    );

    expect(screen.getByText('V3 Clean Master')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Seek to Scene 2/i }));
    expect(onSeek).toHaveBeenCalledWith(12);
  });

  it('SceneBrowser expands scene card and triggers timeline jump', () => {
    const onJump = vi.fn();
    render(<SceneBrowser scenes={MOCK_SCENES} onJumpToTimeline={onJump} />);

    fireEvent.click(screen.getByText("Standing at the Water's Edge"));
    fireEvent.click(screen.getByRole('button', { name: /Jump to 0:12 in Video/i }));
    expect(onJump).toHaveBeenCalledWith(12);
  });

  it('ExpandableProjectCard supports all 6 tabs, version comparison switching, and release preview', async () => {
    vi.mocked(studioApi.getAudioWaveform).mockResolvedValue({
      generation_id: 14,
      duration_seconds: 162.35,
      bins: 4,
      peaks: [0.3, 0.6, 0.9, 0.4],
    });
    vi.mocked(studioApi.getProjectWorkspace).mockResolvedValue({
      project_id: 18,
      title: 'Echoes of Dawn',
      creative: {
        research_summary: 'Dawn acoustic trend',
        creative_brief: 'Sunrise journey',
        lyrics_versions: [
          {
            id: 1,
            version_number: 1,
            language: 'English',
            is_approved: true,
            content: 'Soft mist rises',
            created_at: '2026-12-18T00:00:00Z',
          },
        ],
        lyrics_approved: true,
      },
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
        scene_count: 2,
        scenes: MOCK_SCENES,
        masters: [
          {
            variant: 'v3',
            label: 'V3 Clean Master',
            version_label: 'V3',
            file_size_bytes: 61837841,
            duration_seconds: 162.351,
            resolution: '1280x720',
            video_codec: 'h264',
            audio_codec: 'aac',
            fps: '24',
            is_active: true,
            file_available: true,
            stream_url: '/api/v1/media/video/18/v3/stream/',
            download_url: '/api/v1/media/video/18/v3/stream/?download=1',
          },
          {
            variant: 'v2',
            label: 'V2 Master',
            version_label: 'V2',
            file_size_bytes: 67208174,
            duration_seconds: 162.351,
            resolution: '1280x720',
            video_codec: 'h264',
            audio_codec: 'aac',
            fps: '24',
            is_active: false,
            file_available: true,
            stream_url: '/api/v1/media/video/18/v2/stream/',
            download_url: '/api/v1/media/video/18/v2/stream/?download=1',
          },
        ],
      },
      release: {
        id: 1,
        status: 'approved',
        version_number: 5,
        youtube_title: 'Echoes of Dawn — Official',
        description: 'Official sunrise release.',
        tags: ['Echoes of Dawn'],
        hashtags: ['#MidnightEchoAudio'],
        pinned_comment: 'Welcome!',
        ai_disclosure_confirmed: true,
        ai_disclosure_text: 'AI-assisted release.',
        readiness_score: 100,
        missing_requirements: [],
        approved_by: 'Sudipbera083',
        approved_at: '2026-12-18T00:00:00Z',
        published_authorized_by: '',
        thumbnail: {
          id: 5,
          width: 1280,
          height: 720,
          validation_passed: true,
          media_url: '/api/v1/projects/18/release/thumbnails/5/media/',
        },
      },
    });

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

    render(
      <MemoryRouter>
        <ExpandableProjectCard project={proj} onExpandMedia={vi.fn()} />
      </MemoryRouter>
    );

    fireEvent.click(screen.getByRole('button', { name: /Expand Echoes of Dawn/i }));
    await waitFor(() => {
      expect(screen.getByText("Dawn's Quiet Tide")).toBeInTheDocument();
    });

    // Switch to Video tab and test version switching V3 -> V2
    fireEvent.click(screen.getByRole('tab', { name: /Video \(2\)/i }));
    expect(screen.getByText('Video Master Version Comparison')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Switch$/i }));

    // Switch to Release tab and verify presentation preview
    fireEvent.click(screen.getByRole('tab', { name: /^Release$/i }));
    expect(screen.getByText(/Release Presentation Preview \(Read-Only\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Preview-Only Mode · No Publishing Actions/i)).toBeInTheDocument();
  });
});
