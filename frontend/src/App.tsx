import { BrowserRouter, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { AgentMonitorPage } from './pages/AgentMonitorPage';
import { AudioValidationPage } from './pages/AudioValidationPage';
import { AutonomousCommandCenterPage } from './pages/AutonomousCommandCenterPage';
import { LyricsStudioPage } from './pages/LyricsStudioPage';
import { MonitoringPage } from './pages/MonitoringPage';
import { MusicProductionPage } from './pages/MusicProductionPage';
import { OverviewPage } from './pages/OverviewPage';
import { ProviderHealthPage } from './pages/ProviderHealthPage';
import { PublishingCalendarPage } from './pages/PublishingCalendarPage';
import { PublishingConsolePage } from './pages/PublishingConsolePage';
import { PublishingMonitorPage } from './pages/PublishingMonitorPage';
import { ReleaseStudioPage } from './pages/ReleaseStudioPage';
import { ResearchPage } from './pages/ResearchPage';
import { SEOStudioPage } from './pages/SEOStudioPage';
import { SettingsPage } from './pages/SettingsPage';
import { SongIdeasPage } from './pages/SongIdeasPage';
import { ThumbnailStudioPage } from './pages/ThumbnailStudioPage';
import { VideoProductionPage } from './pages/VideoProductionPage';
import { VideoValidationPage } from './pages/VideoValidationPage';
import { YouTubeAnalyticsPage } from './pages/YouTubeAnalyticsPage';

export function App() {
  return (
    <BrowserRouter>
      <Layout>
        <Routes>
          <Route path="/" element={<OverviewPage />} />
          <Route path="/command-center" element={<AutonomousCommandCenterPage />} />
          <Route path="/research" element={<ResearchPage />} />
          <Route path="/ideas" element={<SongIdeasPage />} />
          <Route path="/lyrics" element={<LyricsStudioPage />} />
          <Route path="/music" element={<MusicProductionPage />} />
          <Route path="/audio-validation" element={<AudioValidationPage />} />
          <Route path="/video" element={<VideoProductionPage />} />
          <Route path="/video-validation" element={<VideoValidationPage />} />
          <Route path="/thumbnails" element={<ThumbnailStudioPage />} />
          <Route path="/seo" element={<SEOStudioPage />} />
          <Route path="/release-studio" element={<ReleaseStudioPage />} />
          <Route path="/publishing" element={<PublishingCalendarPage />} />
          <Route path="/publishing-console" element={<PublishingConsolePage />} />
          <Route path="/publishing-monitor" element={<PublishingMonitorPage />} />
          <Route path="/analytics" element={<YouTubeAnalyticsPage />} />
          <Route path="/agents" element={<AgentMonitorPage />} />
          <Route path="/monitoring" element={<MonitoringPage />} />
          <Route path="/provider-health" element={<ProviderHealthPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Routes>
      </Layout>
    </BrowserRouter>
  );
}

export default App;
