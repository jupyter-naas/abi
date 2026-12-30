'use client';

/** The facts of the task, beside it at full size: its project, its workflow, its owner, and when it was made. */
import { useTranslations } from 'next-intl';
import { Since } from '@/components/work/since';
import type { Project } from '@/lib/work/types';
import type { PanelState } from './panel-state';
import { Facts, Section } from './section';

export function TaskDetails({ panel, project, workflow }: { panel: PanelState; project: Project | null; workflow: string | null }) {
  const t = useTranslations('work.details');
  const tBoard = useTranslations('work.board');
  const tCard = useTranslations('work.card');
  const tCommon = useTranslations('common');
  const { task, detail, onOpen } = panel;
  return (
    <Section title={t('title')} testId="work-details">
      <Facts
        items={[
          project && { id: 'project', name: tBoard('project'), value: project.name },
          Boolean(workflow) && { id: 'workflow', name: t('workflow'), value: workflow },
          task.parent_id !== null && {
            id: 'parent',
            name: t('subtaskOf'),
            value: (
              <button type="button" className="work-panel-text-link" onClick={() => task.parent_id !== null && onOpen(task.parent_id)}>
                #{task.parent_id}
              </button>
            ),
          },
          task.owner_id !== null && detail.you
            ? { id: 'owner', name: tCommon('owner'), value: tCard(task.owner_id === detail.you ? 'ownerYou' : 'ownerOther') }
            : null,
          { id: 'created', name: tCommon('created'), value: <Since at={task.created_at} /> },
        ]}
      />
    </Section>
  );
}
