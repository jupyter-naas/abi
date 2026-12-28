'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { useText, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { Dialog } from '@/components/ui/dialog';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';
import {
  blockerMessage,
  fetchMovePlan,
  losingLabel,
  moveWorkspace,
  planSections,
  type MovePlan,
} from './organization-move';

/**
 * Confirms moving the workspace to `to`: reads the plan when it opens and lists what the move
 * changes. A blocker (or a plan that cannot be read) disables Confirm. `onMoved` runs once the
 * move is made; a refused move keeps the dialog open with the reason.
 *
 * The people who reach the workspace only through their role in its organization (`losing`) are
 * listed with a box each, ticked: kept, they become members of the workspace in the new
 * organization (never its admins), without any mail. Unticked, the move takes it from them.
 */
export function MoveOrganizationDialog({
  workspaceId,
  workspaceName,
  from,
  to,
  onCancel,
  onMoved,
}: {
  workspaceId: string;
  workspaceName: string;
  from: { id: string; label: string };
  to: { id: string; label: string } | null;
  onCancel: () => void;
  onMoved: (to: { id: string; label: string }) => Promise<void> | void;
}) {
  const t = useTranslations('settings.workspace.general.move');
  const tc = useTranslations('common');
  const text = useText();
  const [plan, setPlan] = useState<MovePlan | null>(null);
  const [blocked, setBlocked] = useState<Text | null>(null);
  const [loading, setLoading] = useState(false);
  const [moving, setMoving] = useState(false);
  const [error, setError] = useState<Text | null>(null);
  // The user ids of `losing` NOT kept: every one is kept until unticked.
  const [left, setLeft] = useState<Set<string>>(new Set());
  const targetId = to?.id;

  useEffect(() => {
    setPlan(null);
    setBlocked(null);
    setError(null);
    setLeft(new Set());
    if (!targetId) return;
    let cancelled = false;
    setLoading(true);
    void fetchMovePlan(workspaceId, targetId).then((answer) => {
      if (cancelled) return;
      setLoading(false);
      if (answer.ok) {
        setPlan(answer.value);
        if (answer.value.blockers.length > 0) setBlocked(blockerMessage(answer.value.blockers[0]));
      } else {
        setBlocked(answer.message);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [workspaceId, targetId]);

  const ready = !!plan && plan.allowed && !blocked && !loading && !moving;
  const confirm = async () => {
    if (!ready || !to) return;
    setMoving(true);
    setError(null);
    const losing = plan?.losing ?? [];
    const answer =
      losing.length > 0
        ? await moveWorkspace(
            workspaceId,
            to.id,
            losing.map((p) => p.user_id).filter((id) => !left.has(id))
          )
        : await moveWorkspace(workspaceId, to.id);
    if (!answer.ok) {
      setMoving(false);
      setError(answer.message);
      return;
    }
    try {
      await onMoved(to);
    } finally {
      setMoving(false);
    }
  };
  const sections = plan ? planSections(plan, from.label) : [];
  const losing = plan?.losing ?? [];
  const toggle = (userId: string, kept: boolean) =>
    setLeft((current) => {
      const next = new Set(current);
      if (kept) next.delete(userId);
      else next.add(userId);
      return next;
    });

  return (
    <Dialog
      open={!!to}
      size="md"
      title={t('title', { workspace: workspaceName, organization: to?.label ?? '' })}
      onClose={moving ? () => undefined : onCancel}
      onSubmit={() => void confirm()}
      footer={
        <>
          <Button variant="ghost" onClick={onCancel} disabled={moving}>
            {tc('cancel')}
          </Button>
          <Button variant="primary" disabled={!ready} onClick={() => void confirm()} data-move-confirm="">
            {moving ? <Spinner size={14} /> : null}
            {t('confirm')}
          </Button>
        </>
      }
    >
      <div className="space-y-3" data-move-plan="">
        <p className="text-muted-foreground">{t('intro', { from: from.label, to: to?.label ?? '' })}</p>
        {loading ? (
          <p className="flex items-center gap-2 text-muted-foreground">
            <Spinner size={14} /> {t('reading')}
          </p>
        ) : null}
        {blocked ? (
          <div data-move-blocker="">
            <Notice tone="error">{text(blocked)}</Notice>
          </div>
        ) : null}
        {!blocked && losing.length > 0 ? (
          <section data-move-losing="">
            <h3 className="text-sm font-medium">{t('losingTitle', { organization: from.label })}</h3>
            <p className="text-sm text-muted-foreground">{t('losingHint', { organization: to?.label ?? '' })}</p>
            <ul className="mt-1 space-y-1">
              {losing.map((person) => (
                <li key={person.user_id}>
                  <Checkbox
                    label={text(losingLabel(person, from.label))}
                    checked={!left.has(person.user_id)}
                    disabled={moving}
                    onCheckedChange={(kept) => toggle(person.user_id, kept)}
                    data-move-keep={person.user_id}
                  />
                </li>
              ))}
            </ul>
          </section>
        ) : null}
        {!blocked && plan && sections.length === 0 && losing.length === 0 ? (
          <p data-move-nothing="">{t('nothingElse')}</p>
        ) : null}
        {!blocked
          ? sections.map((section) => (
              <section key={section.key} data-move-section={section.key}>
                <h3 className="text-sm font-medium">{text(section.title)}</h3>
                <ul className="list-disc ps-5 text-sm text-muted-foreground">
                  {section.lines.map((line) => text(line)).map((line) => (
                    <li key={line}>{line}</li>
                  ))}
                </ul>
              </section>
            ))
          : null}
        {error ? (
          <div data-move-error="">
            <Notice tone="error">{text(error)}</Notice>
          </div>
        ) : null}
      </div>
    </Dialog>
  );
}
