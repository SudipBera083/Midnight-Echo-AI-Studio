import React, { useState } from 'react';
import { NavLink } from 'react-router-dom';
import {
  Activity,
  BarChart3,
  Bot,
  Calendar,
  CheckCircle2,
  Clapperboard,
  Disc3,
  FileText,
  HeartPulse,
  Image,
  LayoutDashboard,
  Lightbulb,
  Menu,
  Search,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  X,
} from 'lucide-react';

const NAV_ITEMS = [
  { to: '/', label: 'Overview', icon: LayoutDashboard },
  { to: '/command-center', label: 'Command Center', icon: Sparkles },
  { to: '/research', label: 'Research', icon: Search },
  { to: '/ideas', label: 'Song Ideas', icon: Lightbulb },
  { to: '/lyrics', label: 'Lyrics Studio', icon: FileText },
  { to: '/music', label: 'Music Production', icon: Disc3 },
  { to: '/audio-validation', label: 'Audio Validation', icon: ShieldCheck },
  { to: '/video', label: 'Video Production', icon: Clapperboard },
  { to: '/video-validation', label: 'Video Validation', icon: CheckCircle2 },
  { to: '/thumbnails', label: 'Thumbnail Studio', icon: Image },
  { to: '/seo', label: 'SEO Studio', icon: Sparkles },
  { to: '/publishing', label: 'Publishing Calendar', icon: Calendar },
  { to: '/analytics', label: 'YouTube Analytics', icon: BarChart3 },
  { to: '/agents', label: 'Agent Monitor', icon: Bot },
  { to: '/monitoring', label: 'Monitoring', icon: ShieldAlert },
  { to: '/provider-health', label: 'Provider Health', icon: HeartPulse },
  { to: '/settings', label: 'Settings', icon: Settings },
];

export const Layout: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [mobileOpen, setMobileOpen] = useState(false);

  const sidebarContent = (
    <div className="flex h-full flex-col bg-[#111420] border-r border-slate-800/80">
      <div className="flex items-center justify-between px-5 py-5 border-b border-slate-800/80">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-purple-600 to-blue-600 shadow-lg shadow-purple-900/30">
            <Activity className="h-5 w-5 text-white" />
          </div>
          <div>
            <p className="text-xs font-bold tracking-widest text-purple-400">MIDNIGHT ECHO</p>
            <p className="text-[11px] font-medium text-slate-400">AI STUDIO · PHASE 1</p>
          </div>
        </div>
        <button
          className="lg:hidden text-slate-400 hover:text-white"
          onClick={() => setMobileOpen(false)}
          aria-label="Close navigation"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      <nav className="flex-1 overflow-y-auto px-3 py-4 space-y-1">
        {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            end={to === '/'}
            onClick={() => setMobileOpen(false)}
            className={({ isActive }) =>
              `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? 'bg-gradient-to-r from-purple-600/20 to-blue-600/20 text-white border border-purple-500/30'
                  : 'text-slate-400 hover:bg-slate-800/60 hover:text-slate-200'
              }`
            }
          >
            <Icon className="h-4 w-4 shrink-0 text-purple-400" />
            <span>{label}</span>
          </NavLink>
        ))}
      </nav>

      <div className="border-t border-slate-800/80 px-4 py-3 text-xs text-slate-500">
        Zero-Cost Priority · Local Qwen3 + Gemini
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-[#0b0d14] text-slate-100 flex">
      <aside className="hidden lg:block w-64 shrink-0">{sidebarContent}</aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="w-64">{sidebarContent}</div>
          <div className="flex-1 bg-black/60" onClick={() => setMobileOpen(false)} />
        </div>
      )}

      <div className="flex-1 flex flex-col min-w-0">
        <header className="lg:hidden flex items-center justify-between px-4 py-3 bg-[#111420] border-b border-slate-800">
          <button
            onClick={() => setMobileOpen(true)}
            className="text-slate-300 hover:text-white"
            aria-label="Open navigation"
          >
            <Menu className="h-6 w-6" />
          </button>
          <span className="text-sm font-bold tracking-wider text-purple-400">
            MIDNIGHT ECHO AI STUDIO
          </span>
          <div className="w-6" />
        </header>

        <main className="flex-1 p-5 md:p-8 max-w-7xl w-full mx-auto">{children}</main>
      </div>
    </div>
  );
};
