import React, { useState, useEffect, useRef } from 'react';
import { Sidebar } from './components/Sidebar';
import { TopBar } from './components/TopBar';
import { LoginScreen } from './components/LoginScreen';
import { QuickCaptureModal } from './components/QuickCaptureModal';
import { TaskDetailModal } from './components/TaskDetailModal';
import { CommandPalette } from './components/CommandPalette';
import { PlanMyDayModal } from './components/PlanMyDayModal';
import { AIAssistantPanel } from './components/AIAssistantPanel';
import { FocusModeOverlay } from './components/FocusModeOverlay';
import { StartFocusModal } from './components/StartFocusModal';
import { ProjectsModal } from './components/ProjectsModal';
import { FinishDayModal } from './components/FinishDayModal';
import { TodayView } from './views/TodayView';
import { InboxView } from './views/InboxView';
import { KanbanView } from './views/KanbanView';
import { DailyLogView } from './views/DailyLogView';
import { WeeklyReviewView } from './views/WeeklyReviewView';
import { ManualView } from './views/ManualView';
import { CalendarView } from './views/CalendarView';
import { ProjectView } from './views/ProjectView';
import { Task, Project, ActiveView, AIStatus, FocusFinishedResult, FocusSession, DailyQuote } from './types';
import { api } from './services/api';
import { todayNPT, dateStrNPT, nptWallClockToUTCISO } from './utils/time';
import { useFocusTimer } from './hooks/useFocusTimer';


export const App: React.FC = () => {
  const [currentUser, setCurrentUser] = useState<string | null>(null);
  const [isAuthChecking, setIsAuthChecking] = useState(true);

  const [activeView, setActiveView] = useState<ActiveView>('today');
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [aiStatus, setAiStatus] = useState<AIStatus | null>(null);
  const [quote, setQuote] = useState<DailyQuote | null>(null);
  
  const [selectedTask, setSelectedTask] = useState<Task | null>(null);
  const [isDetailOpen, setIsDetailOpen] = useState(false);
  const [isQuickAddOpen, setIsQuickAddOpen] = useState(false);
  const [isCommandPaletteOpen, setIsCommandPaletteOpen] = useState(false);
  const [isPlanDayOpen, setIsPlanDayOpen] = useState(false);
  const [isAIAssistantOpen, setIsAIAssistantOpen] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const [isProjectsOpen, setIsProjectsOpen] = useState(false);
  const [isFinishDayOpen, setIsFinishDayOpen] = useState(false);
  const [selectedProjectId, setSelectedProjectId] = useState<number | null>(null);

  // Focus Timer
  const [focusTargetTask, setFocusTargetTask] = useState<Task | null>(null);
  const [isFocusMinimized, setIsFocusMinimized] = useState(true);
  const focusActiveRef = useRef(false);

  const handleFocusFinished = async (result: FocusFinishedResult) => {
    if (result.sessionId) {
      try {
        const ended = await api.endFocusSession(result.sessionId, {
          actual_minutes: result.actualMinutes,
          status: result.status,
          break_taken: result.breakTaken,
        });
        if (ended.task) handleTaskUpdated(ended.task);
      } catch (err) {
        // Do not fall back to logTaskTime here: if the session was already
        // ended server-side, logging again would double-count the minutes.
        console.error('Failed to end focus session on server:', err);
      }
      return;
    }
    if (result.taskId && result.actualMinutes > 0) {
      try {
        const updated = await api.logTaskTime(result.taskId, result.actualMinutes);
        handleTaskUpdated(updated);
      } catch (err) {
        console.error('Failed to log focus time:', err);
      }
    }
  };

  const focus = useFocusTimer({
    onStarted: (session: FocusSession) => {
      if (session.task) handleTaskUpdated(session.task);
    },
    onFinished: handleFocusFinished,
  });
  useEffect(() => { focusActiveRef.current = focus.isActive && !isFocusMinimized; }, [focus.isActive, isFocusMinimized]);

  const handleQuickToggleFocus = (task: Task) => {
    if (focus.session?.taskId === task.id) {
      if (focus.phase === 'paused') focus.resume();
      else if (focus.phase === 'running') focus.pause();
      else if (focus.phase === 'break') focus.skipBreak();
      return;
    }
    if (focus.isActive) return;
    setIsFocusMinimized(true);
    focus.start(task.id, task.title, task.estimated_minutes || 25);
  };

  const handleMoveToDate = async (taskIds: number[], dueDateIso: string) => {
    await Promise.all(
      taskIds.map(id =>
        api.updateTask(id, { due_date: dueDateIso, status: 'planned' }).then(handleTaskUpdated).catch(console.error)
      )
    );
  };

  // Check auth session
  useEffect(() => {
    const checkAuth = async () => {
      const token = api.getToken();
      if (!token) {
        setIsAuthChecking(false);
        return;
      }
      try {
        const user = await api.getMe();
        setCurrentUser(user.username);
        loadData();
      } catch {
        api.clearToken();
        setCurrentUser(null);
      } finally {
        setIsAuthChecking(false);
      }
    };

    checkAuth();
  }, []);

  // Load workspace data. Two variants because they are not equivalent:
  // `full` is for sign-in and the rare cases where the server may have
  // changed something we did not. `tasksOnly` is for the common case of
  // "the user did one thing" and skips the three requests whose data we
  // already hold. Task mutations previously used the full path, costing
  // 5 requests per click where 1 was needed.
  const loadTasksOnly = async () => {
    try {
      setTasks(await api.getAllTasks());
    } catch (err) {
      console.error("Failed to refresh tasks:", err);
    }
  };

  const loadData = async () => {
    setIsLoading(true);
    try {
      const [tasksRes, projectsRes, aiStatusRes] = await Promise.all([
        api.getAllTasks(),
        api.getProjects(),
        api.getAIStatus().catch(() => null),
      ]);
      setTasks(tasksRes);
      setProjects(projectsRes);
      if (aiStatusRes) setAiStatus(aiStatusRes);
      // Background enhancement: a failed quote must never block the page.
      api.getQuote().then(setQuote).catch(() => setQuote(null));
    } catch (err) {
      console.error("Failed to load workspace data:", err);
    } finally {
      setIsLoading(false);
    }
  };

  // Projects are reference data: small, rarely edited, but a project created
  // in the database console is invisible until the client refetches. Re-fetch
  // on tab focus so that gap is one blur away, not one redeploy away.
  const refreshReferenceData = async () => {
    try {
      setProjects(await api.getProjects());
    } catch (err) {
      console.error("Failed to refresh projects:", err);
    }
  };

  const handleLoginSuccess = (username: string) => {
    setCurrentUser(username);
    loadData();
  };

  const handleLogout = () => {
    api.clearToken();
    setCurrentUser(null);
    setTasks([]);
    setProjects([]);
  };

  // Global Keyboard Shortcuts
  useEffect(() => {
    if (!currentUser) return;

    const handleKeyDown = (e: KeyboardEvent) => {
      const key = e.key.toLowerCase();

      // Focus mode owns the screen: no app shortcuts while a timer runs
      if (focusActiveRef.current) return;

      // Escape closes any open modal even when focus is inside an
      // input/textarea (e.g. the AI assistant chat box).
      if (key === 'escape') {
        setIsQuickAddOpen(false);
        setIsCommandPaletteOpen(false);
        setIsPlanDayOpen(false);
        setIsAIAssistantOpen(false);
        return;
      }

      const target = e.target as HTMLElement;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) {
        return;
      }

      // Plain keys only. A modifier means the browser or the OS owns it.
      const plain = !e.metaKey && !e.ctrlKey && !e.altKey;

      // Without this the browser opens a new window on Cmd/Ctrl+N.
      if (key === 'n' && !plain) {
        e.preventDefault();
        setIsQuickAddOpen(true);
        return;
      }
      if (!plain) return;

      if (key === 'n') {
        e.preventDefault();
        // Today has an always-present capture field, so focus it instead of
        // opening the modal. Cmd/Ctrl+N still opens the full capture.
        if (activeView === 'today') {
          window.dispatchEvent(new Event('nexus:focus-capture'));
        } else {
          setIsQuickAddOpen(true);
        }
        return;
      }

      if (key === '/') {
        e.preventDefault();
        setIsCommandPaletteOpen(true);
        return;
      }

      if (key === 'a') {
        e.preventDefault();
        setIsAIAssistantOpen(true);
        return;
      }

      if (key === 'p') {
        e.preventDefault();
        setIsPlanDayOpen(true);
        return;
      }

      // The manual toggles, so M returns you where you were.
      if (key === 'm') {
        e.preventDefault();
        setActiveView(activeView === 'manual' ? 'today' : 'manual');
        return;
      }

      // 'J' opens project management, which is a modal rather than a view.
      if (key === 'j') {
        e.preventDefault();
        setIsProjectsOpen(true);
        return;
      }

      const NAV_KEYS: Record<string, ActiveView> = {
        t: 'today',
        i: 'inbox',
        k: 'kanban',
        c: 'calendar',
        d: 'dailylog',
        w: 'weeklyreview',
      };
      if (NAV_KEYS[key]) {
        e.preventDefault();
        setActiveView(NAV_KEYS[key]);
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [currentUser, activeView]);

  // Refetch reference data whenever the tab regains focus.
  useEffect(() => {
    if (!currentUser) return;
    const onFocus = () => { refreshReferenceData(); };
    window.addEventListener('focus', onFocus);
    document.addEventListener('visibilitychange', onFocus);
    return () => {
      window.removeEventListener('focus', onFocus);
      document.removeEventListener('visibilitychange', onFocus);
    };
  }, [currentUser]);

  // Task Handlers
  const handleTaskCreated = (newTask: Task) => {
    setTasks(prev => [newTask, ...prev.filter(t => t.id !== newTask.id)]);
    // The POST response is the authoritative task, so no refetch is needed.
    // Projects, tags, AI status and the quote cannot have changed.
  };

  const handleTaskUpdated = (updatedTask: Task) => {
    setTasks(prev => prev.map(t => t.id === updatedTask.id ? updatedTask : t));
    if (selectedTask?.id === updatedTask.id) {
      setSelectedTask(updatedTask);
    }
  };

  const handleProjectCreated = (project: Project) => {
    setProjects(prev => [project, ...prev.filter(p => p.id !== project.id)]);
  };

  const handleProjectDeleted = (projectId: number) => {
    setProjects(prev => prev.filter(p => p.id !== projectId));
    // A deleted project's tasks survive with project_id nulled server
    // side, so the local task objects are now describing a project that
    // no longer exists. Refresh rather than patch them one by one.
    loadTasksOnly();
    if (selectedProjectId === projectId) {
      setSelectedProjectId(null);
      setActiveView('today');
    }
  };

  const handleSelectProject = (projectId: number) => {
    setSelectedProjectId(projectId);
    setActiveView('project');
  };

  const handleTaskDeleted = (taskId: number) => {
    setTasks(prev => prev.filter(t => t.id !== taskId));
    if (selectedTask?.id === taskId) {
      setIsDetailOpen(false);
      setSelectedTask(null);
    }
  };

  const handleToggleComplete = async (task: Task) => {
    try {
      const updated = task.status === 'done'
        ? await api.reopenTask(task.id)
        : await api.completeTask(task.id);
      handleTaskUpdated(updated);
    } catch (err) {
      console.error(err);
    }
  };

  const handleSelectTask = (task: Task) => {
    setSelectedTask(task);
    setIsDetailOpen(true);
  };

  // V2: Start a task (move to doing) by ID
  const handleStartTask = async (taskId: number) => {
    try {
      const task = tasks.find(t => t.id === taskId);
      if (!task) return;
      const updated = task.status === 'doing'
        ? task
        : await api.updateTask(taskId, { status: 'doing' });
      if (updated !== task) handleTaskUpdated(updated);
      setSelectedTask(updated);
      setIsDetailOpen(true);
    } catch (err) {
      console.error('Failed to start task:', err);
    }
  };

  if (isAuthChecking) {
    return (
      <div className="h-screen w-screen flex items-center justify-center text-stone-600 text-xs font-mono" style={{ background: 'rgb(var(--sx-bg))' }}>
        Verifying session...
      </div>
    );
  }

  if (!currentUser) {
    return <LoginScreen onLoginSuccess={handleLoginSuccess} />;
  }

  const todayStr = todayNPT();
  const taskCounts = {
    today: tasks.filter(t => t.status !== 'done' && dateStrNPT(t.due_date) === todayStr).length,
    inbox: tasks.filter(t => t.status === 'inbox').length,
  };
  const projectCounts = tasks.reduce<Record<number, number>>((acc, task) => {
    if (task.project_id && task.status !== 'done') {
      acc[task.project_id] = (acc[task.project_id] ?? 0) + 1;
    }
    return acc;
  }, {});
  const activeProject = projects.find(p => p.id === selectedProjectId) ?? null;
  const focusCandidate =
    (selectedTask && selectedTask.status !== 'done' ? selectedTask : null) ??
    tasks.find(t => t.status === 'doing') ??
    tasks.find(t => t.status !== 'done' && dateStrNPT(t.due_date) === todayStr) ??
    tasks.find(t => t.status !== 'done') ??
    null;

  return (
    <div className="flex h-screen w-screen overflow-hidden select-none" style={{ background: 'rgb(var(--sx-bg))', color: 'rgb(var(--st-200))' }}>
      <Sidebar
        activeView={activeView}
        setActiveView={setActiveView}
        isCollapsed={isSidebarCollapsed}
        setIsCollapsed={setIsSidebarCollapsed}
        taskCounts={taskCounts}
        projects={projects}
        projectCounts={projectCounts}
        activeProjectId={selectedProjectId}
        onSelectProject={handleSelectProject}
        onOpenProjects={() => setIsProjectsOpen(true)}
        isMobileOpen={isMobileMenuOpen}
        onMobileClose={() => setIsMobileMenuOpen(false)}
      />

      <div className="flex-1 flex flex-col min-w-0 h-screen">
        <TopBar
          onOpenMobileMenu={() => setIsMobileMenuOpen(true)}
          onOpenCapture={() => setIsQuickAddOpen(true)}
          onOpenCommandPalette={() => setIsCommandPaletteOpen(true)}
          focus={focus}
          onExpandFocus={() => setIsFocusMinimized(false)}
          onStartFocus={() => focusCandidate && setFocusTargetTask(focusCandidate)}
          canStartFocus={focusCandidate !== null}
          currentUser={currentUser}
          aiStatus={aiStatus}
          onLogout={handleLogout}
        />

        <main className="flex-1 min-h-0 overflow-y-auto p-4 lg:p-6" style={{ background: 'rgb(var(--sx-bg))' }}>
        {isLoading && tasks.length === 0 ? (
          <div className="flex-1 flex items-center justify-center text-xs font-mono" style={{ color: 'rgb(var(--st-600))' }}>
            Syncing workspace data...
          </div>
        ) : (
          <>
            {activeView === 'today' && (
              <TodayView
                tasks={tasks}
                projects={projects}
                quote={quote}
                onSelectTask={handleSelectTask}
                onToggleComplete={handleToggleComplete}
                onTaskCreated={handleTaskCreated}
                onOpenPlanDay={() => setIsPlanDayOpen(true)}
                onStartFocus={setFocusTargetTask}
                activeFocusTaskId={focus.session?.taskId ?? null}
                isFocusPaused={focus.phase === 'paused'}
                onQuickToggleFocus={handleQuickToggleFocus}
                onMoveToToday={(ids) => handleMoveToDate(ids, nptWallClockToUTCISO(todayNPT(), '09', '00'))}
                onOpenFinishDay={() => setIsFinishDayOpen(true)}
              />
            )}

            {activeView === 'inbox' && (
              <InboxView
                tasks={tasks}
                onSelectTask={handleSelectTask}
                onToggleComplete={handleToggleComplete}
                onTaskCreated={handleTaskCreated}
              />
            )}

            {activeView === 'kanban' && (
              <KanbanView
                tasks={tasks}
                projects={projects}
                onSelectTask={handleSelectTask}
                onTaskUpdated={handleTaskUpdated}
              />
            )}

            {activeView === 'calendar' && (
              <CalendarView
                tasks={tasks}
                onSelectTask={handleSelectTask}
                onToggleComplete={handleToggleComplete}
                onTaskCreated={handleTaskCreated}
              />
            )}

            {(activeView === 'dailylog' || activeView === 'weeklyreview') && (
              <div className="space-y-4">
                <div
                  className="flex items-center justify-between pb-3"
                  style={{ borderBottom: '1px solid rgb(var(--sx-border-2))' }}
                >
                  <div className="flex items-center gap-1 p-0.5 rounded-lg" style={{ background: 'rgb(var(--sx-card))', border: '1px solid rgb(var(--sx-border))' }}>
                    <button
                      onClick={() => setActiveView('dailylog')}
                      className="px-3 py-1 rounded text-xs font-medium transition-colors"
                      style={{
                        background: activeView === 'dailylog' ? 'rgb(var(--sx-raised))' : 'transparent',
                        color: activeView === 'dailylog' ? 'rgb(var(--st-100))' : 'rgb(var(--st-500))',
                      }}
                    >
                      Daily
                    </button>
                    <button
                      onClick={() => setActiveView('weeklyreview')}
                      className="px-3 py-1 rounded text-xs font-medium transition-colors"
                      style={{
                        background: activeView === 'weeklyreview' ? 'rgb(var(--sx-raised))' : 'transparent',
                        color: activeView === 'weeklyreview' ? 'rgb(var(--st-100))' : 'rgb(var(--st-500))',
                      }}
                    >
                      Weekly
                    </button>
                  </div>

                  <button
                    onClick={() => api.downloadWorklogCSV(activeView === 'weeklyreview' ? 7 : 1).catch(console.error)}
                    className="px-2.5 py-1 rounded text-xs transition-colors"
                    style={{
                      background: 'rgb(var(--sx-card))',
                      border: '1px solid rgb(var(--sx-border-2))',
                      color: 'rgb(var(--st-400))',
                    }}
                    title="Export focus sessions as CSV"
                  >
                    Export CSV
                  </button>
                </div>

                {activeView === 'dailylog' ? (
                  <DailyLogView onSelectTask={handleSelectTask} />
                ) : (
                  <WeeklyReviewView />
                )}
              </div>
            )}

            {activeView === 'project' && activeProject && (
              <ProjectView
                project={activeProject}
                tasks={tasks}
                onSelectTask={handleSelectTask}
                onToggleComplete={handleToggleComplete}
                onOpenProjects={() => setIsProjectsOpen(true)}
              />
            )}

            {activeView === 'project' && !activeProject && (
              <p className="text-sm" style={{ color: 'rgb(var(--st-500))' }}>
                This project no longer exists.
              </p>
            )}

            {activeView === 'manual' && (
              <ManualView
                tasks={tasks}
                onClose={() => setActiveView('today')}
                onOpenQuickAdd={() => setIsQuickAddOpen(true)}
                onOpenCommandPalette={() => setIsCommandPaletteOpen(true)}
                onOpenAIAssistant={() => setIsAIAssistantOpen(true)}
                onOpenPlanDay={() => setIsPlanDayOpen(true)}
              />
            )}
          </>
        )}
        </main>
      </div>

      {/* Quick Task Capture Modal ('N' shortcut) */}
      <QuickCaptureModal
        isOpen={isQuickAddOpen}
        onClose={() => setIsQuickAddOpen(false)}
        onTaskCreated={handleTaskCreated}
      />

      {/* Task Details Drawer/Modal */}
      <TaskDetailModal
        task={selectedTask}
        isOpen={isDetailOpen}
        onClose={() => {
          setIsDetailOpen(false);
          setSelectedTask(null);
        }}
        onTaskUpdated={handleTaskUpdated}
        onTaskDeleted={handleTaskDeleted}
        projects={projects}
        onStartFocus={(task) => {
          setIsDetailOpen(false);
          setFocusTargetTask(task);
        }}
      />

      {/* Focus Session duration picker */}
      <StartFocusModal
        task={focusTargetTask}
        isOpen={focusTargetTask !== null}
        onClose={() => setFocusTargetTask(null)}
        onStart={(minutes) => {
          const target = focusTargetTask;
          setFocusTargetTask(null);
          if (target && !focus.isActive) {
            setIsFocusMinimized(false);
            focus.start(target.id, target.title, minutes);
          }
        }}
      />

      {/* Command Palette ('/') */}
      <CommandPalette
        isOpen={isCommandPaletteOpen}
        onClose={() => setIsCommandPaletteOpen(false)}
        setActiveView={setActiveView}
        onOpenQuickAdd={() => setIsQuickAddOpen(true)}
        onOpenPlanDay={() => setIsPlanDayOpen(true)}
        onOpenAIAssistant={() => setIsAIAssistantOpen(true)}
        onOpenProjects={() => setIsProjectsOpen(true)}
        tasks={tasks}
        onSelectTask={handleSelectTask}
      />

      <ProjectsModal
        isOpen={isProjectsOpen}
        onClose={() => setIsProjectsOpen(false)}
        projects={projects}
        onProjectCreated={handleProjectCreated}
        onProjectDeleted={handleProjectDeleted}
      />

      <FinishDayModal
        isOpen={isFinishDayOpen}
        onClose={() => setIsFinishDayOpen(false)}
        tasks={tasks}
        onMoveToTomorrow={handleMoveToDate}
      />

      {/* V2: Plan My Day Modal ('P' shortcut) */}
      <PlanMyDayModal
        isOpen={isPlanDayOpen}
        onClose={() => setIsPlanDayOpen(false)}
        onApplyPlan={(taskIds) => {
          // Move all planned tasks to 'planned' status
          taskIds.forEach(id => {
            api.updateTask(id, { status: 'planned' }).then(handleTaskUpdated).catch(console.error);
          });
          setIsPlanDayOpen(false);
        }}
        onStartTask={handleStartTask}
      />

      {/* V2: AI Assistant Panel ('A' shortcut) */}
      <AIAssistantPanel
        isOpen={isAIAssistantOpen}
        onClose={() => setIsAIAssistantOpen(false)}
        onStartTask={handleStartTask}
      />

      {/* Focus Mode clock: fullscreen or minimized corner bar */}
      <FocusModeOverlay
        focus={focus}
        minimized={isFocusMinimized}
        onToggleMinimize={() => setIsFocusMinimized(v => !v)}
      />

    </div>
  );
};

export default App;
