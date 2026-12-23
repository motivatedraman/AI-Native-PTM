import React from 'react';
import { Folder } from 'lucide-react';
import { Project, Task } from '../types';
import { AnimatedCheck } from '../components/TaskCompletionBurst';
import { formatDateNPT, dateStrNPT } from '../utils/time';

interface ProjectViewProps {
  project: Project;
  tasks: Task[];
  onSelectTask: (task: Task) => void;
  onToggleComplete: (task: Task) => void;
  onOpenProjects: () => void;
}

export const ProjectView: React.FC<ProjectViewProps> = ({
  project,
  tasks,
  onSelectTask,
  onToggleComplete,
  onOpenProjects,
}) => {
  const projectTasks = tasks.filter(t => t.project_id === project.id);
  const open = projectTasks
    .filter(t => t.status !== 'done')
    .sort((a, b) => {
      const da = dateStrNPT(a.due_date) || '9999-12-31';
      const db = dateStrNPT(b.due_date) || '9999-12-31';
      if (da !== db) return da.localeCompare(db);
      return new Date(a.created_at).getTime() - new Date(b.created_at).getTime();
    });
  const done = projectTasks.filter(t => t.status === 'done');

  const subtitle = [
    project.description,
    `${open.length} open`,
    `${done.length} done`,
  ].filter(Boolean).join(' · ');

  const renderTask = (task: Task) => {
    const isDone = task.status === 'done';
    return (
      <li
        key={task.id}
        className="flex items-center gap-3 px-3 py-2 rounded transition-colors hover:bg-[rgb(var(--sx-card))]"
      >
        <div onClick={e => e.stopPropagation()} className="flex-shrink-0">
          <AnimatedCheck
            isDone={isDone}
            onClick={e => { e.stopPropagation(); onToggleComplete(task); }}
          />
        </div>
        <button
          onClick={() => onSelectTask(task)}
          className="flex-1 text-left text-sm min-w-0 truncate"
          style={{
            color: isDone ? 'rgb(var(--st-600))' : 'rgb(var(--st-100))',
            textDecoration: isDone ? 'line-through' : 'none',
          }}
        >
          {task.title}
        </button>
        {task.due_date && (
          <span className="text-xs font-mono flex-shrink-0" style={{ color: 'rgb(var(--st-600))' }}>
            {formatDateNPT(task.due_date, { month: 'short', day: 'numeric' })}
          </span>
        )}
      </li>
    );
  };

  return (
    <div className="max-w-3xl space-y-5">
      <div
        className="flex items-end justify-between gap-4 pb-4"
        style={{ borderBottom: '1px solid rgb(var(--sx-border-2))' }}
      >
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span
              className="w-2.5 h-2.5 rounded-full flex-shrink-0"
              style={{ background: project.color || '#6366f1' }}
            />
            <h1 className="text-xl font-semibold text-stone-100 truncate">{project.name}</h1>
          </div>
          <p className="text-sm mt-0.5 truncate" style={{ color: 'rgb(var(--st-500))' }}>
            {subtitle}
          </p>
        </div>
        <button
          onClick={onOpenProjects}
          className="flex-shrink-0 px-2.5 py-1 rounded text-xs transition-colors hover:bg-[rgb(var(--sx-raised))]"
          style={{
            background: 'rgb(var(--sx-card))',
            border: '1px solid rgb(var(--sx-border-2))',
            color: 'rgb(var(--st-400))',
          }}
        >
          Manage
        </button>
      </div>

      {projectTasks.length === 0 ? (
        <div className="py-10 text-center space-y-2">
          <Folder size={28} className="mx-auto" style={{ color: 'rgb(var(--st-600))' }} />
          <p className="text-sm" style={{ color: 'rgb(var(--st-500))' }}>
            No tasks in this project yet.
          </p>
        </div>
      ) : (
        <>
          {open.length > 0 && (
            <ul className="space-y-px">{open.map(renderTask)}</ul>
          )}
          {done.length > 0 && (
            <div className="pt-2">
              <h2
                className="text-[11px] font-semibold uppercase tracking-wider px-3 pb-1.5"
                style={{ color: 'rgb(var(--st-600))' }}
              >
                Completed · {done.length}
              </h2>
              <ul className="space-y-px">{done.map(renderTask)}</ul>
            </div>
          )}
        </>
      )}
    </div>
  );
};
