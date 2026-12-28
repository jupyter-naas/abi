'use client';

import { useEffect } from 'react';
import { useWebSocket } from '@/contexts/websocket-context';
import {
  FOLLOW_ONTOLOGIES_EVENT,
  ONTOLOGY_VERSION_EVENT,
  type FollowedOntologies,
  type OntologyVersionEvent,
} from '@/lib/ontology-history';
import { useAuthStore } from '@/stores/auth';
import { useOntologyStore } from '@/stores/ontology';
import { useOntologyVersions } from '@/stores/ontology-versions';

/**
 * Follows the versions of the ontologies the workspace reads (#2200), on every workspace
 * page: asked again when the socket connects again and when the ontologies change here. What
 * it hears marks the side list (`useOntologyVersions`); the open ontology tells its own page.
 */
export function OntologyVersionsFollower({ workspaceId }: { workspaceId: string }) {
  const { socket } = useWebSocket();
  const me = useAuthStore((state) => state.user?.id ?? null);
  const revision = useOntologyStore((state) => state.graphRefreshTrigger);

  useEffect(() => {
    if (!socket) return;
    const follow = () => {
      socket.emit(FOLLOW_ONTOLOGIES_EVENT, { workspace_id: workspaceId }, (answer: FollowedOntologies) => {
        if (answer?.versions) useOntologyVersions.getState().followed(answer.versions);
      });
    };
    if (socket.connected) follow();
    socket.on('connect', follow);
    return () => { socket.off('connect', follow); };
  }, [socket, workspaceId, revision]);

  useEffect(() => {
    if (!socket) return;
    const heard = (event: OntologyVersionEvent) => useOntologyVersions.getState().heard(event, me);
    socket.on(ONTOLOGY_VERSION_EVENT, heard);
    return () => { socket.off(ONTOLOGY_VERSION_EVENT, heard); };
  }, [socket, me]);

  return null;
}
