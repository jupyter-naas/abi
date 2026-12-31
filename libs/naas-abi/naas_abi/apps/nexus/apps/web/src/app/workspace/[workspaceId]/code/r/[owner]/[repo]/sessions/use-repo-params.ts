import { useParams } from 'next/navigation';
import { decodeSegment } from '../../../../../agent-sessions/lib/agent-sessions-route';

/** The workspace and the repository (`owner/name`) of a page under `/code/r/{owner}/{repo}`. */
export function useRepoParams(): { workspaceId: string; repoId: string; sessionId: string } {
  const params = useParams();
  const one = (key: string) => {
    const value = params?.[key];
    return typeof value === 'string' ? decodeSegment(value) : '';
  };
  return { workspaceId: one('workspaceId'), repoId: `${one('owner')}/${one('repo')}`, sessionId: one('sessionId') };
}
