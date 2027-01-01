'use client';

/**
 * The coordinators panel's state, kept up to date: the caller's coordinators, the requests
 * they settle, their Master and its requests, and whether they may edit Settings › Coordinators.
 *
 * Each part is read once, then again:
 * - after each connect of the workspace's stream and each `reset` (`sync`): the stream has
 *   lost changes, so everything is read again;
 * - when a change names one of the panel's collections (`panelReadsOf`): that part only. The
 *   changes within `PANEL_READ_DELAY_MS` share one read.
 *
 * The open chat follows `chatTurn`: it goes up with each change of a coordinator's chat, and
 * the chat reads its newest page again (`use-coordinator-chat.ts`).
 *
 * A 404 on the Master says the caller has none here (a Member with no role at the
 * organisation): the panel shows the project and workspace coordinators alone, not an error.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useWorkEvents, type WorkspaceWork } from '@/components/work/workspace-work';
import { errorMessage, isWorkError } from '@/lib/work/api';
import {
  anyRead,
  createCoordinatorsApi,
  panelReadsOf,
  sortCoordinators,
  type Coordinator,
  type CoordinatorRequest,
  type CoordinatorsApi,
  type MasterRequest,
  type MasterState,
  type PanelReads,
} from '@/lib/work/coordinators';

/** Changes that come within this time share one read. */
export const PANEL_READ_DELAY_MS = 200;

export interface CoordinatorsState {
  api: CoordinatorsApi | null;
  /** Null until the first read ends. */
  coordinators: Coordinator[] | null;
  coordinatorsError: string | null;
  requests: CoordinatorRequest[] | null;
  requestsError: string | null;
  /** `none`: the caller has no Master through this workspace (a 404). */
  master: MasterState | 'none' | null;
  masterError: string | null;
  masterRequests: MasterRequest[] | null;
  masterRequestsError: string | null;
  /** Settings › Coordinators may be read (the caller is an admin of the organisation). */
  canEditSettings: boolean;
  /** Goes up at each change of a coordinator's chat or threads: the open chat reads again. */
  chatTurn: number;
  /** A coordinator a write gave back: it shows at once. */
  noteCoordinator: (coordinator: Coordinator) => void;
  noteMaster: (master: MasterState) => void;
  /** Read these parts again now. */
  reload: (reads?: Partial<PanelReads>) => void;
}

const EVERYTHING: PanelReads = { coordinators: true, chat: true, requests: true, master: true, masterRequests: true };

export function useCoordinators(shared: WorkspaceWork | null): CoordinatorsState {
  const client = shared?.api.client ?? null;
  const workspaceId = shared?.workspaceId ?? null;
  const api = useMemo(() => (client ? createCoordinatorsApi(client) : null), [client]);
  const [coordinators, setCoordinators] = useState<Coordinator[] | null>(null);
  const [coordinatorsError, setCoordinatorsError] = useState<string | null>(null);
  const [requests, setRequests] = useState<CoordinatorRequest[] | null>(null);
  const [requestsError, setRequestsError] = useState<string | null>(null);
  const [master, setMaster] = useState<MasterState | 'none' | null>(null);
  const [masterError, setMasterError] = useState<string | null>(null);
  const [masterRequests, setMasterRequests] = useState<MasterRequest[] | null>(null);
  const [masterRequestsError, setMasterRequestsError] = useState<string | null>(null);
  const [canEditSettings, setCanEditSettings] = useState(false);
  const [chatTurn, setChatTurn] = useState(0);
  const pending = useRef<PanelReads>({ coordinators: false, chat: false, requests: false, master: false, masterRequests: false });
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const alive = useRef(true);
  // Each read's turn: an answer older than the last one started is dropped.
  const turns = useRef({ coordinators: 0, requests: 0, master: 0, masterRequests: 0 });

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      if (timer.current) clearTimeout(timer.current);
    };
  }, []);

  // Another workspace: nothing of the last one stays.
  useEffect(() => {
    setCoordinators(null);
    setRequests(null);
    setMaster(null);
    setMasterRequests(null);
    setCanEditSettings(false);
    setCoordinatorsError(null);
    setRequestsError(null);
    setMasterError(null);
    setMasterRequestsError(null);
  }, [workspaceId]);

  const read = useCallback(
    (reads: PanelReads) => {
      if (!api || !workspaceId) return;
      const turn = turns.current;
      if (reads.coordinators) {
        const mine = ++turn.coordinators;
        api.list(workspaceId).then(
          (list) => {
            if (!alive.current || mine !== turns.current.coordinators) return;
            setCoordinators(sortCoordinators(list.items));
            setCoordinatorsError(null);
          },
          (err: unknown) => {
            if (alive.current && mine === turns.current.coordinators) setCoordinatorsError(errorMessage(err));
          },
        );
      }
      if (reads.requests) {
        const mine = ++turn.requests;
        api.requests(workspaceId).then(
          (list) => {
            if (!alive.current || mine !== turns.current.requests) return;
            setRequests(list.items);
            setRequestsError(null);
          },
          (err: unknown) => {
            if (alive.current && mine === turns.current.requests) setRequestsError(errorMessage(err));
          },
        );
      }
      if (reads.master) {
        const mine = ++turn.master;
        api.master(workspaceId).then(
          (state) => {
            if (!alive.current || mine !== turns.current.master) return;
            setMaster(state);
            setMasterError(null);
          },
          (err: unknown) => {
            if (!alive.current || mine !== turns.current.master) return;
            if (isWorkError(err, 'not_found')) {
              setMaster('none');
              setMasterError(null);
            } else setMasterError(errorMessage(err));
          },
        );
      }
      if (reads.masterRequests) {
        const mine = ++turn.masterRequests;
        api.masterRequests(workspaceId).then(
          (list) => {
            if (!alive.current || mine !== turns.current.masterRequests) return;
            setMasterRequests(list.items);
            setMasterRequestsError(null);
          },
          (err: unknown) => {
            if (!alive.current || mine !== turns.current.masterRequests) return;
            // No Master here: no requests either.
            if (isWorkError(err, 'not_found')) {
              setMasterRequests([]);
              setMasterRequestsError(null);
            } else setMasterRequestsError(errorMessage(err));
          },
        );
      }
      if (reads.chat) setChatTurn((n) => n + 1);
    },
    [api, workspaceId],
  );

  /** The reads asked within `PANEL_READ_DELAY_MS` go together. */
  const readSoon = useCallback(
    (reads: Partial<PanelReads>) => {
      const kept = pending.current;
      for (const name of Object.keys(EVERYTHING) as (keyof PanelReads)[]) kept[name] = kept[name] || Boolean(reads[name]);
      if (timer.current) return;
      timer.current = setTimeout(() => {
        timer.current = null;
        const asked = pending.current;
        pending.current = { coordinators: false, chat: false, requests: false, master: false, masterRequests: false };
        read(asked);
      }, PANEL_READ_DELAY_MS);
    },
    [read],
  );

  // The first read, and whether the caller may edit Settings › Coordinators (an admin's read).
  useEffect(() => {
    if (!api || !workspaceId) return;
    read(EVERYTHING);
    const controller = new AbortController();
    api.settings(workspaceId, controller.signal).then(
      () => {
        if (!controller.signal.aborted) setCanEditSettings(true);
      },
      () => {
        if (!controller.signal.aborted) setCanEditSettings(false);
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, read]);

  useWorkEvents((event) => {
    if (event.type === 'sync') {
      // The stream lost changes (a connect, a reset): everything is read again.
      readSoon(EVERYTHING);
      return;
    }
    const reads = panelReadsOf(event.change);
    if (anyRead(reads)) readSoon(reads);
  });

  const noteCoordinator = useCallback((coordinator: Coordinator) => {
    setCoordinators((list) =>
      list ? sortCoordinators([...list.filter((c) => c.key !== coordinator.key), coordinator]) : list,
    );
  }, []);
  const noteMaster = useCallback((state: MasterState) => setMaster(state), []);
  const reload = useCallback((reads: Partial<PanelReads> = EVERYTHING) => readSoon(reads), [readSoon]);

  return {
    api,
    coordinators,
    coordinatorsError,
    requests,
    requestsError,
    master,
    masterError,
    masterRequests,
    masterRequestsError,
    canEditSettings,
    chatTurn,
    noteCoordinator,
    noteMaster,
    reload,
  };
}
