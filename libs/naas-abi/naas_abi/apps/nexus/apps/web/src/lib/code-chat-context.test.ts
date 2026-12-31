import { afterEach, describe, expect, it } from 'vitest';
import { useCodeStore } from '@/stores/code';
import { codeChatContext } from './code-chat-context';

const said = (pathname: string) => {
  const { selectedRepoId, activeBranch } = useCodeStore.getState();
  return codeChatContext(pathname, selectedRepoId, activeBranch);
};

afterEach(() => useCodeStore.setState({ selectedRepoId: '', activeBranch: null }));

describe('what the chat says of the open repository', () => {
  it('has the branch that is open, on each tab of its repository', () => {
    useCodeStore.getState().setSelectedRepoId('acme/app');
    useCodeStore.getState().setRuntimeMeta({ activeBranch: 'feat/x' });
    useCodeStore.getState().setSelectedRepoId('acme/app');
    expect(said('/workspace/w1/code/r/acme/app/sessions')).toEqual({ coding: { repo_id: 'acme/app', branch: 'feat/x', path: '.' } });
  });

  it('has no branch of another repository, before and after the page selects its own', () => {
    useCodeStore.setState({ selectedRepoId: 'acme/app', activeBranch: 'feat/x' });
    const other = { coding: { repo_id: 'acme/other', path: '.' } };
    expect(said('/workspace/w1/code/r/acme/other/sessions')).toEqual(other);
    useCodeStore.getState().setSelectedRepoId('acme/other');
    expect(useCodeStore.getState().activeBranch).toBeNull();
    expect(said('/workspace/w1/code/r/acme/other/sessions')).toEqual(other);
  });

  it('says nothing outside a repository', () => {
    expect(said('/workspace/w1/code')).toBeNull();
    expect(codeChatContext(null, 'acme/app', 'main')).toBeNull();
  });
});
