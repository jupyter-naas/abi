/**
 * What authorized an event (#1869, S7 of the Activity ↔ Permissions epic), as Activity's
 * inspector says it: IAM's record of the call (`ActionPerformed`, `ActionDenied`, #1865) of the
 * event's trace, the one of an action its type realizes first (`GET …/events/authorization`), or
 * the record itself when the event is one. Without React.
 */
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { platformAccessPath } from '@/components/access/access-paths';
import { simulatorHref } from '@/components/access/simulator/simulator-model';
import { eventTime, eventTraceId, isDenialType } from './activity-model';

const ABI = 'http://ontology.naas.ai/abi/';
export const ACTION_PERFORMED = `${ABI}ActionPerformed`;

/** How the record was found: an action the event's type realizes, another of its span, or
 *  another of the same call. */
export type AuthorizationMatch = 'action' | 'span' | 'trace' | 'self';

/** One of IAM's records, as the API answers it. */
export interface AuthorizationRecord {
  /** The record's own event IRI. */
  uri: string;
  type: string;
  decision: 'allowed' | 'denied';
  action: string;
  action_class?: string | null;
  access_level?: string | null;
  resource: string | null;
  /** `performed`, `denied`, or `not_found` (refused and hidden). */
  outcome: string | null;
  /** IAM's reason: `allow`, `explicit_deny`, `implicit_deny`… */
  reason: string | null;
  policy_id: string | null;
  statement_index: number | null;
  statement_sid: string | null;
  /** Whose statement decided: `actor`, `user` or `token`. */
  decided_by?: string | null;
  policy_scope?: string | null;
  principal_id: string | null;
  actor_id?: string | null;
  trace_id?: string | null;
  span_id?: string | null;
  at?: string | null;
  match: AuthorizationMatch;
}

/** `GET …/events/authorization`. */
export interface EventAuthorization {
  trace_id: string;
  /** The actions the event's type realizes (`abi:realizesAction`). */
  realizes: string[];
  /** Best first. Empty: IAM recorded nothing for the call. */
  records: AuthorizationRecord[];
  /** False: the event log could not be read. */
  available: boolean;
}

export interface AuthorizationQuery {
  trace_id: string;
  span_id?: string | null;
  event_type?: string | null;
  at?: string | null;
}

/** An action record (`ActionPerformed`, `ActionDenied`). */
export function isActionRecord(event: PlatformEvent): boolean {
  return event._class_uri === ACTION_PERFORMED || isDenialType(event._class_uri);
}

function text(value: unknown): string | null {
  if (typeof value === 'string') return value.trim() || null;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return null;
}

/** What to ask the API of `event`, or null: an action record answers for itself, and an event
 *  without a trace cannot be joined to one. */
export function authorizationQuery(event: PlatformEvent): AuthorizationQuery | null {
  if (isActionRecord(event)) return null;
  const trace = eventTraceId(event);
  if (!trace) return null;
  return {
    trace_id: trace,
    span_id: text(event.span_id) ?? text(event.spanId),
    event_type: event._class_uri,
    at: eventTime(event),
  };
}

/** An action record read as its own authorization (its fields name the decision). */
export function ownAuthorization(event: PlatformEvent): AuthorizationRecord | null {
  if (!isActionRecord(event)) return null;
  const action = text(event.action_name);
  if (!action) return null;
  const index = Number.parseInt(text(event.statement_index) ?? '', 10);
  return {
    uri: event._uri,
    type: event._class_uri,
    decision: event._class_uri === ACTION_PERFORMED ? 'allowed' : 'denied',
    action,
    action_class: text(event.action_class),
    access_level: text(event.access_level),
    resource: text(event.resource_name),
    outcome: text(event.outcome),
    reason: text(event.decision_reason),
    policy_id: text(event.policy_id),
    statement_index: Number.isFinite(index) ? index : null,
    statement_sid: text(event.statement_sid),
    decided_by: text(event.decided_by),
    policy_scope: text(event.policy_scope),
    principal_id: text(event.principal_id),
    actor_id: text(event.actor_id),
    trace_id: text(event.trace_id),
    span_id: text(event.span_id),
    at: eventTime(event),
    match: 'self',
  };
}

/** "Allowed", "Denied", or "Denied (hidden)" for a refusal answered as not found. */
export function decisionText(record: Pick<AuthorizationRecord, 'decision' | 'outcome'>): string {
  if (record.decision === 'allowed') return 'Allowed';
  return record.outcome === 'not_found' ? 'Denied (hidden as not found)' : 'Denied';
}

/** The deciding statement: its sid, else its index. */
export function statementText(record: Pick<AuthorizationRecord, 'statement_sid' | 'statement_index'>): string | null {
  if (record.statement_sid) return record.statement_sid;
  return record.statement_index === null || record.statement_index === undefined ? null : `#${record.statement_index}`;
}

/** The policy's page under Access › Policies. */
export function policyHref(policyId: string): string {
  return platformAccessPath('policies', policyId);
}

/** The Simulator asked the record's question again: its principal, action and resource. */
export function recordSimulatorHref(record: Pick<AuthorizationRecord, 'principal_id' | 'actor_id' | 'action' | 'resource'>): string {
  return simulatorHref({
    principal: record.principal_id ?? record.actor_id ?? '',
    action: record.action,
    resource: record.resource ?? '',
  });
}

/** The heading of the block: the record authorized the event, or only shares its call. */
export function authorizationHeading(record: Pick<AuthorizationRecord, 'match'>): string {
  return record.match === 'trace' ? 'In the same call' : 'Authorized by';
}

/** Why there is no record, in plain words. */
export const NO_RECORD =
  'No authorization record for this event. IAM records the write and admin actions it allowed and every refusal; an allowed read, the engine’s own account, a record sampled out or an event recorded before the log of actions has none.';
export const NO_TRACE = 'This event names no trace, so its authorization cannot be found.';
