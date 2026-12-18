import React, { useEffect, useState } from 'react';
import { Link, NavLink } from 'react-router-dom';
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
  LogIn,
  LogOut,
  Menu,
  Search,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  UploadCloud,
  User as UserIcon,
  X,
} from 'lucide-react';
import { studioApi, type AuthUser } from '../api/client';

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
  { to: '/release-studio', label: 'Release Studio', icon: UploadCloud },
  { to: '/publishing', label: 'Publishing Calendar', icon: Calendar },
  { to: '/publishing-console', label: 'Publishing Console', icon: UploadCloud },
  { to: '/publishing-monitor', label: 'Publishing Monitor', icon: Activity },
  { to: '/analytics', label: 'YouTube Analytics', icon: BarChart3 },
  { to: '/agents', label: 'Agent Monitor', icon: Bot },
  { to: '/monitoring', label: 'Monitoring', icon: ShieldAlert },
  { to: '/provider-health', label: 'Provider Health', icon: HeartPulse },
  { to: '/settings', label: 'Settings', icon: Settings },
];

const TOP_NAV_LINKS = [
  { to: '/', label: 'Command Center' },
  { to: '/#projects', label: 'Projects' },
  { to: '/command-center', label: 'Production Pipeline' },
  { to: '/release-studio', label: 'Release Studio' },
  { to: '/analytics', label: 'Analytics' },
  { to: '/provider-health', label: 'Providers' },
  { to: '/monitoring', label: 'System Monitoring' },
];

export const Layout: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [showLogin, setShowLogin] = useState(false);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [authError, setAuthError] = useState('');
  const [authBusy, setAuthBusy] = useState(false);

  useEffect(() => {
    void studioApi.ensureCsrfToken();
    studioApi
      .getCurrentUser()
      .then((u) => setUser(u))
      .catch(() => setUser(null));
  }, []);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthBusy(true);
    setAuthError('');
    try {
      const u = await studioApi.login(username, password);
      setUser(u);
      setShowLogin(false);
      setPassword('');
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : 'Sign-in failed');
    } finally {
      setAuthBusy(false);
    }
  };

  const handleLogout = async () => {
    try {
      await studioApi.logout();
    } finally {
      setUser(null);
    }
  };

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
        <header className="sticky top-0 z-30 flex items-center justify-between gap-3 px-4 md:px-6 py-3 bg-[#111420]/95 backdrop-blur border-b border-slate-800/80">
          <div className="flex items-center gap-3 min-w-0">
            <button
              onClick={() => setMobileOpen(true)}
              className="lg:hidden text-slate-300 hover:text-white"
              aria-label="Open navigation"
            >
              <Menu className="h-6 w-6" />
            </button>
            <span className="lg:hidden text-sm font-bold tracking-wider text-purple-400 truncate">
              MIDNIGHT ECHO AI STUDIO
            </span>
            <nav aria-label="Top navigation" className="hidden xl:flex items-center gap-1">
              {TOP_NAV_LINKS.map((item) => (
                <Link
                  key={item.label}
                  to={item.to}
                  className="rounded-md px-2.5 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-800/70 hover:text-white transition-colors"
                >
                  {item.label}
                </Link>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-2 shrink-0">
            {user ? (
              <div className="flex items-center gap-2">
                <span className="inline-flex items-center gap-1.5 rounded-full border border-slate-700 bg-slate-800/80 px-2.5 py-1 text-xs text-slate-200">
                  <UserIcon className="h-3.5 w-3.5 text-purple-400" />
                  <span>{user.username}</span>
                  {user.is_operator && (
                    <span className="rounded bg-purple-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-purple-300">
                      Operator
                    </span>
                  )}
                </span>
                <button
                  onClick={handleLogout}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800/60 hover:bg-slate-800 px-2.5 py-1.5 text-xs text-slate-300"
                  title="Sign out"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  <span className="hidden sm:inline">Sign out</span>
                </button>
              </div>
            ) : (
              <button
                onClick={() => setShowLogin(true)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-purple-500/40 bg-purple-600/20 hover:bg-purple-600/30 px-3 py-1.5 text-xs font-semibold text-purple-200"
              >
                <LogIn className="h-3.5 w-3.5" />
                <span>Operator Sign In</span>
              </button>
            )}
          </div>
        </header>

        <main className="flex-1 p-5 md:p-8 max-w-7xl w-full mx-auto">{children}</main>
      </div>

      {showLogin && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Operator Sign In"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4"
        >
          <form
            onSubmit={handleLogin}
            className="w-full max-w-sm rounded-xl border border-slate-700 bg-[#111420] p-6 space-y-4 shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-base font-bold text-white">Operator Sign In</h2>
              <button
                type="button"
                onClick={() => setShowLogin(false)}
                className="text-slate-400 hover:text-white"
                aria-label="Close sign in"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {authError && (
              <p className="rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-2 text-xs text-red-300">
                {authError}
              </p>
            )}
            <div>
              <label className="block text-xs font-medium text-slate-400 mb-1">Username</label>
              <input
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-400 mb-1">Password</label>
              <input
                required
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-lg bg-[#0b0d14] border border-slate-700 px-3 py-2 text-sm text-white"
              />
            </div>
            <button
              type="submit"
              disabled={authBusy}
              className="w-full rounded-lg bg-gradient-to-r from-purple-600 to-blue-600 hover:from-purple-500 hover:to-blue-500 py-2 text-sm font-semibold text-white disabled:opacity-50"
            >
              {authBusy ? 'Signing in...' : 'Sign In'}
            </button>
          </form>
        </div>
      )}
    </div>
  );
};
