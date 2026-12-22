'use client';

import { Suspense, useCallback, useState } from 'react';
import dynamic from 'next/dynamic';
import { useTranslations } from 'next-intl';
import { Loading } from '@/components/ui/spinner';
import type { Loaded } from './system-api';
import { useSharedJobFailures } from './orchestrations/failures';
import { SystemFrame, SystemRefresh } from './system-frame';
import { SystemOverview } from './system-overview';
import { useSystemResource } from './system-resource';
import { SystemServices } from './system-services';
import { SYSTEM_VIEWS, type SystemView } from './system-tabs';
import type {
  JetStreamSummary,
  KernelServicesView,
  ModulesView,
  NatsConnection,
  NatsServer,
  Overview,
} from './system-types';
import { SourceNote } from './system-ui';

const POLL_MS = 10_000;

// The heavier views load on first open: importing them all up front made the
// route thousands of modules, slow to compile in dev and to load and leave.
const JobsTab = dynamic(() => import('./orchestrations/jobs').then((m) => m.JobsTab), { ssr: false, loading: () => <Loading /> });
const AgentsTab = dynamic(() => import('./agents/agents').then((m) => m.AgentsTab), { ssr: false, loading: () => <Loading /> });
const TracesPage = dynamic(() => import('./traces/traces-page').then((m) => m.TracesPage), { ssr: false, loading: () => <Loading /> });
const SystemModules = dynamic(() => import('./system-modules').then((m) => m.SystemModules), { ssr: false, loading: () => <Loading /> });
const SystemNats = dynamic(() => import('./system-nats').then((m) => m.SystemNats), { ssr: false, loading: () => <Loading /> });
const ActivityDashboard = dynamic(() => import('@/components/activity/activity-dashboard').then((m) => m.ActivityDashboard), {
  ssr: false,
  loading: () => <Loading />,
});
const RequestsDashboard = dynamic(() => import('@/components/requests/requests-dashboard').then((m) => m.RequestsDashboard), {
  ssr: false,
  loading: () => <Loading />,
});

// Views that lay out their own panes edge to edge (no padding, no page scroll).
const OWN_REFRESH: SystemView[] = ['events', 'requests', 'orchestrations', 'agents', 'traces'];
const FLUSH: readonly SystemView[] = ['orchestrations', 'agents', 'traces', 'events', 'requests'];
// Views that draw their own title: Orchestrations names the open job there, with a way back;
// Traces puts its Search · Live tabs under its header; Activity its Overview · Events · Graph · Types
// tabs above it, and the number of event types beside its title; Requests (#1873) its Overview ·
// Requests · Actors tabs, and the number of requests of its frame.
const OWN_HEADER: readonly SystemView[] = ['orchestrations', 'traces', 'events', 'requests'];

function Failed({ state }: { state: Extract<Loaded<unknown>, { ok: false }> }) {
  const t = useTranslations('settings.platform.system.failed');
  const tc = useTranslations('common');
  return <SourceNote label={state.status === 403 ? tc('access') : t('thisView')} reason={state.reason} />;
}

function View<T>({ state, render }: { state: Loaded<T> | null; render: (data: T) => React.ReactNode }) {
  if (state === null) return <Loading />;
  return state.ok ? <>{render(state.data)}</> : <Failed state={state} />;
}

function SystemViewBody({ view }: { view: SystemView }) {
  const t = useTranslations('settings.platform.system.views');
  const [nonce, setNonce] = useState(0);
  const refresh = useCallback(() => setNonce((n) => n + 1), []);
  const on = (v: SystemView) => ({ enabled: view === v, intervalMs: POLL_MS, nonce });
  const overview = useSystemResource<Overview>('/overview', on('overview'));
  const services = useSystemResource<KernelServicesView>('/services', on('services'));
  const modules = useSystemResource<ModulesView>('/modules', on('modules'));
  const server = useSystemResource<NatsServer>('/nats/server', on('nats'));
  const connections = useSystemResource<NatsConnection[]>('/nats/connections', on('nats'));
  const jetstream = useSystemResource<JetStreamSummary>('/nats/jetstream', on('nats'));
  // Runs that failed since the admin last looked (the shell polls them for the sidebar).
  const { failures, markSeen } = useSharedJobFailures();
  const meta = SYSTEM_VIEWS.find((v) => v.id === view) ?? SYSTEM_VIEWS[0];
  const title = t(`${meta.id}.title`);
  const description = t(`${meta.id}.description`);

  return (
    <SystemFrame
      title={title}
      subtitle={description}
      actions={
        // Events streams; Jobs, Agents and Traces (whose Live mode streams) have their own refresh.
        OWN_REFRESH.includes(view) ? undefined : <SystemRefresh onClick={refresh} />
      }
      flush={FLUSH.includes(view)}
      bare={OWN_HEADER.includes(view)}
    >
      {view === 'overview' && <View state={overview} render={(data) => <SystemOverview overview={data} />} />}
      {view === 'services' && <View state={services} render={(data) => <SystemServices view={data} />} />}
      {view === 'orchestrations' && (
        <JobsTab
          nonce={nonce}
          title={title}
          description={description}
          failures={failures}
          onFailuresSeen={markSeen}
        />
      )}
      {view === 'agents' && <AgentsTab nonce={nonce} />}
      {view === 'traces' && <TracesPage nonce={nonce} />}
      {view === 'modules' && (
        <View state={modules} render={(data) => <SystemModules view={data} onChanged={refresh} />} />
      )}
      {view === 'nats' && <SystemNats server={server} connections={connections} jetstream={jetstream} />}
      {view === 'events' && <ActivityDashboard nonce={nonce} />}
      {view === 'requests' && <RequestsDashboard scope="platform" nonce={nonce} />}
    </SystemFrame>
  );
}

/** One System or Activity page: kernel services, modules, jobs, the NATS network and
 *  what happens on them. The Platform Settings shell shows it to whoever holds nexus:ReadSystem. */
export function SystemPage({ view }: { view: SystemView }) {
  return (
    <Suspense fallback={<Loading />}>
      <SystemViewBody view={view} />
    </Suspense>
  );
}
