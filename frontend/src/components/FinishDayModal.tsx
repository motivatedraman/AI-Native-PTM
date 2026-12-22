import React, { useState } from 'react';
import { X, CheckCircle2, ArrowRight, Clock } from 'lucide-react';
import { Task } from '../types';
import { todayNPT, dateStrNPT, nptWallClockToUTCISO } from '../utils/time';

interface FinishDayModalProps {
  isOpen: boolean;
  onClose: () => void;
  tasks: Task[];
  onMoveToTomorrow: (taskIds: number[], tomorrowIso: string) => Promise<void>;
}

function getTomorrowDateStr(): string {
  const today = todayNPT();
  const [y, m, d] = today.split('-').map(Number);
  const next = new Date(y, m - 1, d + 1);
  return next.toLocaleDateString('sv-SE');
}

function formatMins(mins: number): string {
  if (mins <= 0) return '0m';
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  if (h === 0) return `${m}m`;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

export const FinishDayModal: React.FC<FinishDayModalProps> = ({
  isOpen,
  onClose,
  tasks,
  onMoveToTomorrow,
}) => {
  const [isMoving, setIsMoving] = useState(false);

  if (!isOpen) return null;

  const today = todayNPT();
  const completedToday = tasks.filter(
    t => t.status === 'done' && dateStrNPT(t.completed_at) === today
  );
  const remainingToday = tasks.filter(
    t => t.status !== 'done' && dateStrNPT(t.due_date) === today
  );
  const loggedMinutesToday = tasks
    .filter(t => dateStrNPT(t.due_date) === today || dateStrNPT(t.completed_at) === today)
    .reduce((sum, t) => sum + (t.spent_minutes || 0), 0);

  const handleDeferAll = async () => {
    if (remainingToday.length === 0 || isMoving) return;
    setIsMoving(true);
    try {
      const tomorrowIso = nptWallClockToUTCISO(getTomorrowDateStr(), '09', '00');
      await onMoveToTomorrow(
        remainingToday.map(t => t.id),
        tomorrowIso
      );
      onClose();
    } finally {
      setIsMoving(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/60 backdrop-blur-sm p-4 pt-[10vh]"
      onClick={e => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="w-full max-w-md rounded-xl overflow-hidden view-enter"
        style={{
          background: 'rgb(var(--sx-modal))',
          border: '1px solid rgb(var(--sx-border-2))',
          boxShadow: 'var(--shadow-modal)',
        }}
      >
        <div
          className="flex items-center justify-between px-4 py-3"
          style={{ borderBottom: '1px solid rgb(var(--sx-border))' }}
        >
          <h2 className="text-sm font-semibold text-stone-100">Finish day</h2>
          <button
            onClick={onClose}
            className="p-1 rounded transition-colors"
            style={{ color: 'rgb(var(--st-500))' }}
            aria-label="Close"
          >
            <X size={16} />
          </button>
        </div>

        <div className="p-4 space-y-4">
          {/* Compact summary row */}
          <div className="grid grid-cols-2 gap-3">
            <div
              className="rounded-lg p-3"
              style={{
                background: 'rgb(var(--sx-card))',
                border: '1px solid rgb(var(--sx-border))',
              }}
            >
              <div className="flex items-center gap-1.5 text-xs" style={{ color: 'rgb(var(--st-500))' }}>
                <CheckCircle2 size={13} style={{ color: 'var(--success)' }} />
                Completed
              </div>
              <div className="text-lg font-mono font-semibold text-stone-100 mt-1">
                {completedToday.length}
              </div>
            </div>

            <div
              className="rounded-lg p-3"
              style={{
                background: 'rgb(var(--sx-card))',
                border: '1px solid rgb(var(--sx-border))',
              }}
            >
              <div className="flex items-center gap-1.5 text-xs" style={{ color: 'rgb(var(--st-500))' }}>
                <Clock size={13} style={{ color: 'rgb(var(--am-400))' }} />
                Logged
              </div>
              <div className="text-lg font-mono font-semibold text-stone-100 mt-1">
                {formatMins(loggedMinutesToday)}
              </div>
            </div>
          </div>

          {remainingToday.length > 0 ? (
            <div className="space-y-2">
              <p className="text-xs" style={{ color: 'rgb(var(--st-500))' }}>
                {remainingToday.length} unfinished task{remainingToday.length === 1 ? '' : 's'} still scheduled for today:
              </p>
              <ul className="max-h-40 overflow-y-auto space-y-1">
                {remainingToday.map(t => (
                  <li
                    key={t.id}
                    className="text-xs truncate px-2.5 py-1.5 rounded"
                    style={{
                      background: 'rgb(var(--sx-card))',
                      color: 'rgb(var(--st-300))',
                    }}
                  >
                    {t.title}
                  </li>
                ))}
              </ul>
              <button
                onClick={handleDeferAll}
                disabled={isMoving}
                className="w-full flex items-center justify-center gap-2 py-2 px-3 rounded-lg text-xs font-medium transition-colors disabled:opacity-50"
                style={{
                  background: 'rgb(var(--am-600))',
                  color: '#fff',
                }}
              >
                <span>{isMoving ? 'Moving…' : 'Move remaining to tomorrow'}</span>
                <ArrowRight size={13} />
              </button>
            </div>
          ) : (
            <p className="text-sm text-center py-2" style={{ color: 'rgb(var(--st-400))' }}>
              Everything scheduled for today is done.
            </p>
          )}
        </div>
      </div>
    </div>
  );
};
