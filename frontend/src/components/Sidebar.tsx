import React, { useState } from 'react';
import {
  Calendar,
  Inbox,
  Kanban,
  Clock,
  ChevronLeft,
  ChevronDown,
  Plus,
  X,
  CalendarDays,
} from 'lucide-react';
import { ActiveView, Project } from '../types';

interface SidebarProps {
  activeView: ActiveView;
  setActiveView: (view: ActiveView) => void;
  isCollapsed: boolean;
  setIsCollapsed: (collapsed: boolean) => void;
  taskCounts: {
    today: number;
    inbox: number;
  };
  projects: Project[];
  projectCounts: Record<number, number>;
  activeProjectId: number | null;
  onSelectProject: (projectId: number) => void;
  onOpenProjects: () => void;
  isMobileOpen?: boolean;
  onMobileClose?: () => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  activeView,
  setActiveView,
  isCollapsed,
  setIsCollapsed,
  taskCounts,
  projects,
  projectCounts,
  activeProjectId,
  onSelectProject,
  onOpenProjects,
  isMobileOpen = false,
  onMobileClose,
}) => {
  const [projectsExpanded, setProjectsExpanded] = useState(true);

  const navItems = [
    { id: 'today', label: 'Today', icon: Calendar, badge: taskCounts.today },
    { id: 'inbox', label: 'Inbox', icon: Inbox, badge: taskCounts.inbox },
    { id: 'kanban', label: 'Kanban', icon: Kanban },
    { id: 'calendar', label: 'Calendar', icon: CalendarDays },
    { id: 'dailylog', label: 'Log', icon: Clock },
  ];

  const handleNavClick = (viewId: string) => {
    setActiveView(viewId as ActiveView);
    onMobileClose?.();
  };

  const handleProjectClick = (projectId: number) => {
    onSelectProject(projectId);
    onMobileClose?.();
  };

  return (
    <>
      {isMobileOpen && (
        <div
          className="fixed inset-0 bg-black/70 backdrop-blur-sm z-40 lg:hidden"
          onClick={onMobileClose}
        />
      )}

      <aside
        className={`
          fixed lg:relative inset-y-0 left-0 z-50 lg:z-auto
          flex flex-col lg:flex-shrink-0
          border-r transition-all duration-200 select-none
          ${isCollapsed ? 'w-16' : 'w-60'}
          h-screen
          ${isMobileOpen ? 'translate-x-0' : '-translate-x-full lg:translate-x-0'}
        `}
        style={{ background: 'rgb(var(--sx-surface))', borderColor: 'rgb(var(--sx-border))' }}
      >
        {isMobileOpen && (
          <button
            onClick={onMobileClose}
            className="absolute top-3 right-3 p-1.5 rounded-md text-stone-400 hover:text-stone-200 transition-colors z-10 lg:hidden"
            style={{ background: 'rgb(var(--sx-card))' }}
            aria-label="Close navigation"
          >
            <X size={16} />
          </button>
        )}

        {/* Brand row, aligned with the top bar */}
        <div
          className={`flex-shrink-0 flex items-center h-12 px-3 ${isCollapsed ? 'justify-center' : 'justify-between'}`}
          style={{ borderBottom: '1px solid rgb(var(--sx-border))' }}
        >
          {isCollapsed ? (
            <button
              onClick={() => setIsCollapsed(false)}
              className="w-8 h-8 rounded-md flex items-center justify-center text-sm font-bold cursor-pointer transition-colors hover:bg-[rgb(var(--sx-raised))]"
              style={{
                background: 'rgb(var(--sx-raised))',
                border: '1px solid rgb(var(--sx-border-2))',
                color: 'rgb(var(--accent-text))',
              }}
              title="Expand sidebar"
            >
              ✦
            </button>
          ) : (
            <>
              <div className="flex items-center gap-2.5 min-w-0">
                <div
                  className="w-7 h-7 rounded-md flex items-center justify-center text-xs font-bold flex-shrink-0"
                  style={{
                    background: 'rgb(var(--sx-raised))',
                    border: '1px solid rgb(var(--sx-border-2))',
                    color: 'rgb(var(--accent-text))',
                  }}
                >
                  ✦
                </div>
                <span className="font-semibold text-sm tracking-tight text-stone-100 truncate">
                  Nexus OS
                </span>
              </div>
              <button
                onClick={() => setIsCollapsed(true)}
                className="p-1.5 rounded-md text-stone-500 hover:text-stone-200 hover:bg-[rgb(var(--sx-card))] transition-colors hidden lg:block"
                title="Collapse sidebar"
                aria-label="Collapse sidebar"
              >
                <ChevronLeft size={15} />
              </button>
            </>
          )}
        </div>

        <div className="flex-1 min-h-0 overflow-y-auto pb-3">
          <nav className="px-2 py-2 space-y-0.5">
            {navItems.map((item) => {
              const Icon = item.icon;
              const isActive =
                activeView === item.id ||
                (item.id === 'dailylog' && activeView === 'weeklyreview');
              return (
                <button
                  key={item.id}
                  onClick={() => handleNavClick(item.id)}
                  className={`w-full flex items-center h-8 rounded-md text-sm transition-colors ${
                    isCollapsed ? 'justify-center' : 'gap-2.5 px-2.5'
                  } ${
                    isActive
                      ? 'bg-[rgb(var(--sx-raised))] text-stone-100 font-medium'
                      : 'text-stone-400 hover:bg-[rgb(var(--sx-card))] hover:text-stone-200'
                  }`}
                  title={isCollapsed ? item.label : undefined}
                >
                  <Icon
                    size={15}
                    className="flex-shrink-0"
                    style={{ color: isActive ? 'rgb(var(--accent-text))' : undefined }}
                  />
                  {!isCollapsed && <span className="flex-1 text-left">{item.label}</span>}
                  {!isCollapsed && item.badge !== undefined && item.badge > 0 && (
                    <span
                      className="px-1.5 py-0.5 text-[10px] rounded font-mono"
                      style={{
                        background: 'rgb(var(--sx-chip))',
                        color: 'rgb(var(--st-400))',
                      }}
                    >
                      {item.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Projects are direct navigation, not hidden behind a modal */}
          <div className="px-2 mt-2">
            {isCollapsed ? (
              <div className="my-2 mx-2" style={{ borderTop: '1px solid rgb(var(--sx-border))' }} />
            ) : (
              <div className="flex items-center justify-between pl-2.5 pr-1 py-1">
                <button
                  onClick={() => setProjectsExpanded(v => !v)}
                  className="flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wider transition-colors hover:text-stone-300"
                  style={{ color: 'rgb(var(--st-600))' }}
                >
                  <ChevronDown
                    size={12}
                    className={`transition-transform ${projectsExpanded ? 'rotate-0' : '-rotate-90'}`}
                  />
                  Projects
                </button>
                <button
                  onClick={onOpenProjects}
                  className="p-1 rounded text-stone-500 hover:text-stone-200 hover:bg-[rgb(var(--sx-card))] transition-colors"
                  title="Create or manage projects"
                  aria-label="Create or manage projects"
                >
                  <Plus size={13} />
                </button>
              </div>
            )}

            {(projectsExpanded || isCollapsed) && (
              <div className="space-y-0.5">
                {projects.length === 0 && !isCollapsed && (
                  <button
                    onClick={onOpenProjects}
                    className="w-full text-left px-2.5 py-1.5 rounded-md text-xs text-stone-500 hover:text-stone-300 hover:bg-[rgb(var(--sx-card))] transition-colors"
                  >
                    No projects yet
                  </button>
                )}
                {projects.map((project) => {
                  const isActive = activeView === 'project' && activeProjectId === project.id;
                  const count = projectCounts[project.id] ?? 0;
                  return (
                    <button
                      key={project.id}
                      onClick={() => handleProjectClick(project.id)}
                      className={`w-full flex items-center h-8 rounded-md text-sm transition-colors ${
                        isCollapsed ? 'justify-center' : 'gap-2.5 px-2.5'
                      } ${
                        isActive
                          ? 'bg-[rgb(var(--sx-raised))] text-stone-100 font-medium'
                          : 'text-stone-400 hover:bg-[rgb(var(--sx-card))] hover:text-stone-200'
                      }`}
                      title={isCollapsed ? project.name : undefined}
                    >
                      <span
                        className="w-2 h-2 rounded-full flex-shrink-0"
                        style={{ background: project.color || '#6366f1' }}
                      />
                      {!isCollapsed && (
                        <>
                          <span className="flex-1 text-left truncate">{project.name}</span>
                          {count > 0 && (
                            <span
                              className="px-1.5 py-0.5 text-[10px] rounded font-mono"
                              style={{
                                background: 'rgb(var(--sx-chip))',
                                color: 'rgb(var(--st-400))',
                              }}
                            >
                              {count}
                            </span>
                          )}
                        </>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </aside>
    </>
  );
};
