'use client';

/**
 * "Authorized by" in Activity's inspector (#1869): the action IAM decided for the event's call,
 * the decision and the policy that matched, with links to the policy and to the Simulator asked
 * the same question. An action record answers from its own fields; another event asks the API
 * for the records of its trace once. Without a record, it says so plainly.
 */
import Link from 'next/link';
import { useEffect, useState, type ReactNode } from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Loading } from '@/components/ui/spinner';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { simulatorHref } from '@/components/access/simulator/simulator-model';
import { eventActor } from './activity-model';
import type { ActivityApi } from './activity-api';
import {
  NO_RECORD,
  NO_TRACE,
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
        {NO_TRACE}
      </p>
    );
  } else if (!current || current.status === 'loading') {
    body = <Loading label="Looking for IAM's record…" />;
  } else if (current.status === 'failed') {
    body = (
      <p className="text-sm text-muted-foreground" data-authorized-none="failed">
        Its authorization cannot be read: {current.reason}
      </p>
    );
  } else if (!current.answer.available) {
    body = (
      <p className="text-sm text-muted-foreground" data-authorized-none="unavailable">
        The event log cannot be read, so its authorization cannot be found.
      </p>
    );
  } else if (current.answer.records.length === 0) {
    const realizes = current.answer.realizes;
    body = (
      <div className="space-y-2" data-authorized-none="no-record">
        <p className="text-sm text-muted-foreground">{NO_RECORD}</p>
        {realizes.length === 1 ? (
          <Link
            className="text-sm text-primary underline-offset-4 hover:underline"
            data-link="simulator"
            href={simulatorHref({ principal: eventActor(event) ?? '', action: realizes[0] })}
          >
            Ask the Simulator about {realizes[0]}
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
            {others.length} more {others.length === 1 ? 'action' : 'actions'} recorded in this call:{' '}
            {others.map((r) => r.action).join(', ')}
          </p>
        ) : null}
      </>
    );
  }

  const heading = own ? 'Authorization' : current?.status === 'ready' && current.answer.records[0] ? authorizationHeading(current.answer.records[0]) : 'Authorized by';
  return (
    <section className="activity-authorized" aria-label={heading} data-authorized-by="">
      <h4 className="activity-authorized-title">{heading}</h4>
      {body}
    </section>
  );
}

function RecordFacts({ record, onOpenEvent }: { record: AuthorizationRecord; onOpenEvent?: (uri: string) => void }) {
  const statement = statementText(record);
  return (
    <div className="space-y-2" data-authorization-record={record.uri} data-match={record.match}>
      <dl className="activity-fields">
        <dt>Action</dt>
        <dd className="data-mono">{record.action}</dd>
        <dt>Decision</dt>
        <dd>
          <Badge variant={record.decision === 'allowed' ? 'success' : 'destructive'} data-decision={record.decision}>
            {decisionText(record)}
          </Badge>
          {record.reason ? <span className="ml-2 text-muted-foreground">{record.reason}</span> : null}
        </dd>
        <dt>Policy</dt>
        <dd>
          {record.policy_id ? (
            <>
              <Link className="data-mono text-primary underline-offset-4 hover:underline" data-link="policy" href={policyHref(record.policy_id)}>
                {record.policy_id}
              </Link>
              {statement ? <span className="ml-2 text-muted-foreground">statement {statement}</span> : null}
              {record.decided_by ? <span className="ml-2 text-muted-foreground">({record.decided_by}’s)</span> : null}
            </>
          ) : (
            <span className="text-muted-foreground">None matched</span>
          )}
        </dd>
        {record.principal_id ? (
          <>
            <dt>Principal</dt>
            <dd className="data-mono">{record.principal_id}</dd>
          </>
        ) : null}
        {record.resource ? (
          <>
            <dt>Resource</dt>
            <dd className="data-mono">{record.resource}</dd>
          </>
        ) : null}
      </dl>
      <div className="flex flex-wrap items-center gap-3">
        <Link className="text-sm text-primary underline-offset-4 hover:underline" data-link="simulator" href={recordSimulatorHref(record)}>
          Simulate this decision
        </Link>
        {record.match !== 'self' && onOpenEvent ? (
          <Button variant="link" size="sm" data-link="record" onClick={() => onOpenEvent(record.uri)}>
            Open IAM’s record
          </Button>
        ) : null}
      </div>
    </div>
  );
}
