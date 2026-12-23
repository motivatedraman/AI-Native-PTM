import React, { useState } from 'react';
import { Clock, LogOut, Menu, Plus, Search, Timer } from 'lucide-react';
import { AIStatus } from '../types';
import { FocusTimerApi } from '../hooks/useFocusTimer';
import { ThemeToggle } from './ThemeToggle';

function formatCountdown(ms: number): string {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, '0');
  const ss = String(s).padStart(2, '0');
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

interface TopBarProps {
  onOpenMobileMenu: () => void;
  onOpenCapture: () => void;
  onOpenCommandPalette: () => void;
  focus: FocusTimerApi;
  onExpandFocus: () => void;
  onStartFocus: () => void;
  canStartFocus: boolean;
  currentUser: string | null;
  aiStatus: AIStatus | null;
  onLogout: () => void;
}

export const TopBar: React.FC<TopBarProps> = ({
  onOpenMobileMenu,
  onOpenCapture,
  onOpenCommandPalette,
  focus,
  onExpandFocus,
  onStartFocus,
  canStartFocus,
  currentUser,
  aiStatus,
  onLogout,
}) => {
  const [isUserMenuOpen, setIsUserMenuOpen] = useState(false);

  const session = focus.session;
  const timerLabel =
    focus.phase === 'break'
      ? 'Break'
      : focus.phase === 'paused'
        ? 'Paused'
        : session?.taskTitle ?? '';
  const displayMs = focus.phase === 'break' ? focus.breakRemainingMs : focus.remainingMs;
  const aiReady = Boolean(aiStatus?.is_configured && aiStatus?.is_healthy);

  const iconBtn =
    'flex items-center justify-center gap-1.5 h-8 px-2 rounded-md text-xs transition-colors';

  return (
    <header
      className="flex-shrink-0 flex items-center gap-1.5 h-12 px-3 lg:px-4 border-b"
      style={{ background: 'rgb(var(--sx-surface))', borderColor: 'rgb(var(--sx-border))' }}
    >
      <button
        onClick={onOpenMobileMenu}
        className={`${iconBtn} lg:hidden text-stone-400 hover:text-stone-200 hover:bg-[rgb(var(--sx-card))]`}
        title="Open navigation"
        aria-label="Open navigation"
      >
        <Menu size={18} />
      </button>

      <div className="flex-1 min-w-0 flex items-center">
        <button
          onClick={onOpenCommandPalette}
          className="flex items-center gap-2 h-8 w-full max-w-md px-2.5 rounded-md text-xs text-stone-400 transition-colors hover:text-stone-200"
          style={{ background: 'rgb(var(--sx-card))', border: '1px solid rgb(var(--sx-border))' }}
          title="Search or run a command (/)"
        >
          <Search size={14} className="flex-shrink-0" />
          <span className="truncate hidden sm:inline">Search or jump to…</span>
          <kbd className="kbd-badge ml-auto hidden md:inline-flex">/</kbd>
        </button>
      </div>

      <button
        onClick={() => { if (session) onExpandFocus(); }}
        className={`${iconBtn} min-w-0 ${
          session
            ? 'text-stone-100 hover:bg-[rgb(var(--sx-raised))]'
            : 'text-stone-500 cursor-default'
        }`}
        title={session ? 'Open focus view' : 'No timer running'}
      >
        <Clock size={14} className="flex-shrink-0" />
        {session ? (
          <>
            <span className="hidden md:inline max-w-[160px] truncate text-xs">{timerLabel}</span>
            <span className="font-mono tabular-nums text-xs">{formatCountdown(displayMs)}</span>
          </>
        ) : (
          <span className="hidden md:inline text-xs">No timer</span>
        )}
      </button>

      <button
        onClick={session ? onExpandFocus : onStartFocus}
        disabled={!session && !canStartFocus}
        className={`${iconBtn} disabled:opacity-40 ${
          session
            ? 'text-amber-300 bg-[rgb(var(--sx-raised))]'
            : 'text-stone-300 hover:bg-[rgb(var(--sx-card))]'
        }`}
        style={{ border: '1px solid rgb(var(--sx-border))' }}
        title={session ? 'Open focus view' : canStartFocus ? 'Start a focus session' : 'Add a task first'}
      >
        <Timer size={14} />
        <span className="hidden sm:inline">Focus</span>
      </button>

      <button
        onClick={onOpenCapture}
        className={`${iconBtn} text-stone-300 hover:text-stone-100 hover:bg-[rgb(var(--sx-card))]`}
        style={{ border: '1px solid rgb(var(--sx-border))' }}
        title="Capture task (N)"
      >
        <Plus size={14} />
        <span className="hidden lg:inline">Capture</span>
        <kbd className="kbd-badge hidden xl:inline-flex">N</kbd>
      </button>

      <ThemeToggle />

      <div className="relative">
        <button
          onClick={() => setIsUserMenuOpen(v => !v)}
          className={`${iconBtn} pl-1 pr-1.5 text-stone-300 hover:bg-[rgb(var(--sx-card))]`}
          title="Account and AI status"
          aria-haspopup="menu"
          aria-expanded={isUserMenuOpen}
        >
          <span
            className="relative flex items-center justify-center w-6 h-6 rounded-full text-[11px] font-semibold"
            style={{ background: 'rgb(var(--sx-raised))', color: 'rgb(var(--st-200))' }}
          >
            {currentUser ? currentUser[0].toUpperCase() : 'U'}
            <span
              className="absolute -bottom-0.5 -right-0.5 w-2 h-2 rounded-full"
              style={{
                background: aiReady ? 'var(--success)' : 'rgb(var(--st-600))',
                border: '1px solid rgb(var(--sx-surface))',
              }}
            />
          </span>
          <span className="hidden xl:inline max-w-[96px] truncate">{currentUser}</span>
        </button>

        {isUserMenuOpen && (
          <>
            <div className="fixed inset-0 z-40" onClick={() => setIsUserMenuOpen(false)} />
            <div
              role="menu"
              className="absolute right-0 top-full mt-1.5 z-50 w-60 rounded-lg p-1.5 view-enter"
              style={{
                background: 'rgb(var(--sx-modal))',
                border: '1px solid rgb(var(--sx-border-2))',
                boxShadow: 'var(--shadow-modal)',
              }}
            >
              <div className="px-2 py-2" style={{ borderBottom: '1px solid rgb(var(--sx-border))' }}>
                <div className="text-xs font-medium text-stone-100 truncate">{currentUser}</div>
                <div className="flex items-center gap-1.5 mt-1 text-[11px]" style={{ color: 'rgb(var(--st-500))' }}>
                  <span
                    className="w-1.5 h-1.5 rounded-full flex-shrink-0"
                    style={{ background: aiReady ? 'var(--success)' : 'rgb(var(--st-600))' }}
                  />
                  <span className="truncate">
                    {aiStatus?.is_configured
                      ? `${aiStatus.provider.toUpperCase()} · ${aiStatus.model}`
                      : 'AI not configured'}
                  </span>
                </div>
              </div>
              <button
                role="menuitem"
                onClick={() => { setIsUserMenuOpen(false); onLogout(); }}
                className="w-full flex items-center gap-2 px-2 py-2 mt-1 rounded text-xs text-stone-300 hover:text-stone-100 hover:bg-[rgb(var(--sx-hover))] transition-colors"
              >
                <LogOut size={13} />
                Sign out
              </button>
            </div>
          </>
        )}
      </div>
    </header>
  );
};
