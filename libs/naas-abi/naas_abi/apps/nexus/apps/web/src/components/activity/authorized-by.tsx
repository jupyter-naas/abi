'use client';

/**
 * "Authorized by" in Activity's inspector (#1869): the action IAM decided for the event's call,
 * the decision and the policy that matched, with links to the policy and to the Simulator asked
 * the same question. An action record answers from its own fields; another event asks the API
 * for the records of its trace once. Without a record, it says so plainly.
 */
import Link from 'next/link';
import { useEffect, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Loading } from '@/components/ui/spinner';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { simulatorHref } from '@/components/access/simulator/simulator-model';
import { eventActor } from './activity-model';
import type { ActivityApi } from './activity-api';
import {
  authorizationHeading,
  authorizationQuery,
  decisionText,
  ownAuthorization,
  policyHref,
  recordSimulatorHref,
  statementText,
  type AuthorizationRecord,
  type EventAuthorization,
} from './event-authorization';

type Read =
  | { status: 'loading' }
  | { status: 'ready'; answer: EventAuthorization }
  | { status: 'failed'; reason: string };

export function AuthorizedBy({
  event,
  api,
  onOpenEvent,
}: {
  event: PlatformEvent;
  api: Pick<ActivityApi, 'authorization'>;
  /** Opens another event (the record) in the inspector, by IRI. */
  onOpenEvent?: (uri: string) => void;
}) {
  const t = useTranslations('activity.authorization');
  const text = useText();
  const own = ownAuthorization(event);
  const query = own ? null : authorizationQuery(event);
  const ask = api.authorization;
  const asked = query ? JSON.stringify(query) : null;
  const [read, setRead] = useState<{ asked: string; read: Read } | null>(null);

  useEffect(() => {
    if (!asked || !ask) return;
    let live = true;
    setRead({ asked, read: { status: 'loading' } });
    void ask(JSON.parse(asked)).then((answer) => {
      if (!live) return;
      setRead({
        asked,
        read: answer.ok ? { status: 'ready', answer: answer.data } : { status: 'failed', reason: answer.reason },
      });
    });
    return () => {
      live = false;
    };
  }, [asked, ask]);

  // Without the route (a page that reads no authorization), only a record says its own.
  if (!own && !ask) return null;

  const current: Read | null = own
    ? null
    : !query
      ? null
      : read?.asked === asked
        ? read.read
        : { status: 'loading' };

  let body: ReactNode;
  if (own) {
    body = <RecordFacts record={own} />;
  } else if (!query) {
    body = (
      <p className="text-sm text-muted-foreground" data-authorized-none="no-trace">
        {t('noTrace')}
      </p>
    );
  } else if (!current || current.status === 'loading') {
    body = <Loading label={t('looking')} />;
  } else if (current.status === 'failed') {
    body = (
      <p className="text-sm text-muted-foreground" data-authorized-none="failed">
        {t('failed', { reason: current.reason })}
      </p>
    );
  } else if (!current.answer.available) {
    body = (
      <p className="text-sm text-muted-foreground" data-authorized-none="unavailable">
        {t('unavailable')}
      </p>
    );
  } else if (current.answer.records.length === 0) {
    const realizes = current.answer.realizes;
    body = (
      <div className="space-y-2" data-authorized-none="no-record">
        <p className="text-sm text-muted-foreground">{t('noRecord')}</p>
        {realizes.length === 1 ? (
          <Link
            className="text-sm text-primary underline-offset-4 hover:underline"
            data-link="simulator"
            href={simulatorHref({ principal: eventActor(event) ?? '', action: realizes[0] })}
          >
            {t('askSimulator', { action: realizes[0] })}
          </Link>
        ) : null}
      </div>
    );
  } else {
    const [best, ...others] = current.answer.records;
    body = (
      <>
        <RecordFacts record={best} onOpenEvent={onOpenEvent} />
        {others.length ? (
          <p className="mt-2 text-xs text-muted-foreground" data-authorized-others={others.length}>
            {t('others', { count: others.length, actions: others.map((r) => r.action).join(', ') })}
          </p>
        ) : null}
      </>
    );
  }

  const heading = own
    ? t('heading')
    : current?.status === 'ready' && current.answer.records[0]
      ? text(authorizationHeading(current.answer.records[0]))
      : t('authorizedBy');
  return (
    <section className="activity-authorized" aria-label={heading} data-authorized-by="">
      <h4 className="activity-authorized-title">{heading}</h4>
      {body}
    </section>
  );
}

function RecordFacts({ record, onOpenEvent }: { record: AuthorizationRecord; onOpenEvent?: (uri: string) => void }) {
  const t = useTranslations('activity.authorization');
  const tc = useTranslations('common');
  const text = useText();
  const statement = statementText(record);
  return (
    <div className="space-y-2" data-authorization-record={record.uri} data-match={record.match}>
      <dl className="activity-fields">
        <dt>{t('action')}</dt>
        <dd className="data-mono">{record.action}</dd>
        <dt>{t('decision')}</dt>
        <dd>
          <Badge variant={record.decision === 'allowed' ? 'success' : 'destructive'} data-decision={record.decision}>
            {text(decisionText(record))}
          </Badge>
          {record.reason ? <span className="ms-2 text-muted-foreground">{record.reason}</span> : null}
        </dd>
        <dt>{tc('policy')}</dt>
        <dd>
          {record.policy_id ? (
            <>
              <Link className="data-mono text-primary underline-offset-4 hover:underline" data-link="policy" href={policyHref(record.policy_id)}>
                {record.policy_id}
              </Link>
              {statement ? <span className="ms-2 text-muted-foreground">{t('statement', { statement })}</span> : null}
              {record.decided_by ? (
                <span className="ms-2 text-muted-foreground">{t('decidedBy', { owner: record.decided_by })}</span>
              ) : null}
            </>
          ) : (
            <span className="text-muted-foreground">{t('noneMatched')}</span>
          )}
        </dd>
        {record.principal_id ? (
          <>
            <dt>{t('principal')}</dt>
            <dd className="data-mono">{record.principal_id}</dd>
          </>
        ) : null}
        {record.resource ? (
          <>
            <dt>{tc('resource')}</dt>
            <dd className="data-mono">{record.resource}</dd>
          </>
        ) : null}
      </dl>
      <div className="flex flex-wrap items-center gap-3">
        <Link className="text-sm text-primary underline-offset-4 hover:underline" data-link="simulator" href={recordSimulatorHref(record)}>
          {t('simulate')}
        </Link>
        {record.match !== 'self' && onOpenEvent ? (
          <Button variant="link" size="sm" data-link="record" onClick={() => onOpenEvent(record.uri)}>
            {t('openRecord')}
          </Button>
        ) : null}
      </div>
    </div>
  );
}
