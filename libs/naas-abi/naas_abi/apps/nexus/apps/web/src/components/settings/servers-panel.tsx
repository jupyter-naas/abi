'use client';

import { useState, useEffect, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import {
  Server,
  Plus,
  Trash2,
  RefreshCw,
  Circle,
  Wifi,
  WifiOff,
  Loader2,
  ExternalLink,
  Cloud,
  HardDrive,
  Pencil,
} from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button, buttonVariants } from '@/components/ui/button';
import { Checkbox } from '@/components/ui/checkbox';
import { useConfirm } from '@/components/ui/dialogs';
import { Input } from '@/components/ui/input';
import { SettingsPageHeader, SettingsFilterSelect, SettingsTableToolbar, settingsTable } from '@/components/settings/settings-ui';
import { EmptyState } from '@/components/ui/empty-state';
import { Field } from '@/components/ui/field';
import { Loading } from '@/components/ui/spinner';
import { Notice } from '@/components/ui/notice';
import { Card } from '@/components/ui/card';
import { TablePager, usePagedRows } from '@/components/settings/users-table/table-pager';
import { getApiUrl, getOllamaUrl } from '@/lib/config';
import {
  useServersStore,
  type Server as ServerType,
  type ServerType as ServerTypeEnum,
  type SavedServerType,
  serverTypeLabels,
} from '@/stores/servers';

/** The types a new server can have; each one's description is `servers.types.<id>`. */
const serverTypeOptions: { id: ServerTypeEnum }[] = [{ id: 'ollama' }, { id: 'vllm' }, { id: 'llamacpp' }, { id: 'custom' }];

const statusColors: Record<ServerType['status'], string> = {
  online: 'text-primary',
  offline: 'text-destructive',
  checking: 'text-amber-600 dark:text-amber-400',
  unknown: 'text-muted-foreground',
};

const SERVER_STATUSES: ServerType['status'][] = ['online', 'offline', 'checking', 'unknown'];

/**
 * Inference servers of one workspace (servers are stored per workspace). Shown in
 * Organization Settings > Servers, where `workspacePicker` switches the workspace.
 */
export function ServersPanel({
  workspaceId,
  workspacePicker,
}: {
  workspaceId: string | null;
  workspacePicker?: ReactNode;
}) {
  const {
    servers,
    loading,
    fetchServers,
    addServer,
    updateServer,
    deleteServer,
    toggleServer,
    checkServerHealth,
    checkAllServers,
    setCurrentWorkspace,
  } = useServersStore();

  const [mounted, setMounted] = useState(false);
  const [showAddForm, setShowAddForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [checkingAll, setCheckingAll] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [typeFilter, setTypeFilter] = useState('all');
  const [healthFilter, setHealthFilter] = useState('all');
  const [enabledFilter, setEnabledFilter] = useState('all');
  const { confirm: confirmDelete, dialog: confirmDialog } = useConfirm();
  const t = useTranslations('settings.workspace.shared.servers');
  const tc = useTranslations('common');
  /** A type's name: the product's own, but for Custom and the retired ABI server. */
  const typeLabel = (type: SavedServerType) =>
    type === 'custom' ? t('custom') : type === 'abi' ? t('abiType') : serverTypeLabels[type];

  // New server form
  const [newServer, setNewServer] = useState({
    name: '',
    type: 'ollama' as ServerTypeEnum,
    endpoint: '',
    description: '',
    apiKey: '',
    healthPath: '',
    modelsPath: '',
  });

  // Edit form state
  const [editForm, setEditForm] = useState({
    name: '',
    endpoint: '',
    description: '',
    apiKey: '',
    healthPath: '',
    modelsPath: '',
  });

  useEffect(() => {
    setMounted(true);
  }, []);

  // Fetch servers when workspace changes
  useEffect(() => {
    if (mounted && workspaceId) {
      setCurrentWorkspace(workspaceId);
      fetchServers(workspaceId);
    }
  }, [mounted, workspaceId, fetchServers, setCurrentWorkspace]);

  // Check all servers after fetching
  const firstServerId = servers.length > 0 ? servers[0]?.id : null;
  useEffect(() => {
    if (mounted && servers.length > 0) {
      checkAllServers();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mounted, firstServerId]);

  const handleAdd = async () => {
    if (!newServer.name.trim() || !newServer.endpoint.trim()) return;

    try {
      await addServer({
        name: newServer.name.trim(),
        type: newServer.type,
        endpoint: newServer.endpoint.trim().replace(/\/$/, ''), // Remove trailing slash
        description: newServer.description.trim(),
        enabled: true,
        apiKey: newServer.apiKey || undefined,
        healthPath: newServer.healthPath || undefined,
        modelsPath: newServer.modelsPath || undefined,
      });

      setNewServer({ name: '', type: 'ollama', endpoint: '', description: '', apiKey: '', healthPath: '', modelsPath: '' });
      setShowAddForm(false);
    } catch (error) {
      console.error('Failed to add server:', error);
      setActionError(t('addFailed'));
    }
  };

  const handleDelete = async (id: string) => {
    const ok = await confirmDelete({
      title: t('deleteTitle'),
      description: t('deleteDescription'),
      confirmLabel: tc('delete'),
    });
    if (!ok) return;
    try {
      await deleteServer(id);
    } catch (error) {
      console.error('Failed to delete server:', error);
      setActionError(t('deleteFailed'));
    }
  };

  const handleEdit = (server: ServerType) => {
    setEditingId(server.id);
    setEditForm({
      name: server.name,
      endpoint: server.endpoint,
      description: server.description || '',
      apiKey: server.apiKey || '',
      healthPath: server.healthPath || '',
      modelsPath: server.modelsPath || '',
    });
  };

  const handleSaveEdit = async () => {
    if (!editingId || !editForm.name.trim() || !editForm.endpoint.trim()) return;
    
    try {
      await updateServer(editingId, {
        name: editForm.name.trim(),
        endpoint: editForm.endpoint.trim().replace(/\/$/, ''),
        description: editForm.description.trim(),
        apiKey: editForm.apiKey || undefined,
        healthPath: editForm.healthPath || undefined,
        modelsPath: editForm.modelsPath || undefined,
      });
      
      setEditingId(null);
      setEditForm({ name: '', endpoint: '', description: '', apiKey: '', healthPath: '', modelsPath: '' });
    } catch (error) {
      console.error('Failed to update server:', error);
      setActionError(t('updateFailed'));
    }
  };

  const handleCancelEdit = () => {
    setEditingId(null);
    setEditForm({ name: '', endpoint: '', description: '', apiKey: '', healthPath: '', modelsPath: '' });
  };

  const checkAllDisabled = checkingAll || servers.length === 0;
  const handleCheckAll = async () => {
    setCheckingAll(true);
    await checkAllServers();
    setCheckingAll(false);
  };

  const handleCheckOne = async (id: string) => {
    await checkServerHealth(id);
  };

  // Set default endpoint based on type
  const handleTypeChange = (type: ServerTypeEnum) => {
    const defaultEndpoints: Record<ServerTypeEnum, string> = {
      ollama: getOllamaUrl(),
      vllm: getApiUrl(),
      llamacpp: 'http://localhost:8080',
      custom: getApiUrl(),
    };

    const defaultHealthPaths: Record<ServerTypeEnum, string> = {
      ollama: '/api/tags',
      vllm: '/health',
      llamacpp: '/health',
      custom: '/health',
    };

    const defaultModelsPaths: Record<ServerTypeEnum, string> = {
      ollama: '/api/tags',
      vllm: '/v1/models',
      llamacpp: '/v1/models',
      custom: '/models',
    };

    setNewServer({
      ...newServer,
      type,
      endpoint: newServer.endpoint || defaultEndpoints[type],
      healthPath: defaultHealthPaths[type],
      modelsPath: defaultModelsPaths[type],
    });
  };

  // A type a server can no longer get ('abi'), on rows saved before: filtered too.
  const savedOnlyTypes = [...new Set(servers.map((server) => server.type))].filter(
    (type) => !serverTypeOptions.some((opt) => opt.id === type),
  );

  const query = searchQuery.trim().toLowerCase();
  const filteredServers = servers.filter((server) => {
    if (typeFilter !== 'all' && server.type !== typeFilter) return false;
    if (healthFilter !== 'all' && server.status !== healthFilter) return false;
    if (enabledFilter === 'enabled' && !server.enabled) return false;
    if (enabledFilter === 'disabled' && server.enabled) return false;
    return (
      !query ||
      server.name.toLowerCase().includes(query) ||
      server.endpoint.toLowerCase().includes(query) ||
      (server.description || '').toLowerCase().includes(query)
    );
  });
  // 20 a page: the search and the filters reach every server, and a change of them goes back to
  // the first page.
  const paged = usePagedRows(
    filteredServers,
    JSON.stringify([searchQuery, typeFilter, healthFilter, enabledFilter]),
  );

  // Only block on the first load; later refetches keep showing the cached list.
  if (!mounted || (loading && servers.length === 0)) {
    return <Loading label={t('loading')} />;
  }

  const onlineCount = servers.filter((server) => server.status === 'online').length;
  const enabledCount = servers.filter((server) => server.enabled).length;

  const resetNewServer = () =>
    setNewServer({ name: '', type: 'ollama', endpoint: '', description: '', apiKey: '', healthPath: '', modelsPath: '' });

  const serverIcon = (type: SavedServerType, size: number, className = 'text-muted-foreground') =>
    type === 'ollama' || type === 'llamacpp' ? (
      <HardDrive size={size} className={className} />
    ) : (
      <Cloud size={size} className={className} />
    );

  return (
    <div className="space-y-6">
      <SettingsPageHeader
        title={t('title')}
        badge={t('badge', { count: enabledCount })}
        description={t('description')}
        secondary={[
          ...(workspacePicker ? [{ id: 'workspace', node: workspacePicker }] : []),
          {
            id: 'check-all',
            node: (
              <Button variant="secondary" onClick={handleCheckAll} disabled={checkAllDisabled}>
                <RefreshCw size={16} className={cn(checkingAll && 'animate-spin')} />
                {t('checkAll')}
              </Button>
            ),
            menu: [
              {
                id: 'check-all',
                label: t('checkAll'),
                icon: <RefreshCw size={14} />,
                disabled: checkAllDisabled,
                onSelect: () => void handleCheckAll(),
              },
            ],
          },
        ]}
        actions={
          <>
            <Button onClick={() => setShowAddForm(true)}>
              <Plus size={16} />
              {t('add')}
            </Button>
          </>
        }
      />

      {actionError && <Notice tone="error">{actionError}</Notice>}

      {showAddForm && (
        <Card title={t('addTitle')}>
          <div className="grid gap-4">
            <Field label={t('type')}>
              <div className="grid grid-cols-4 gap-2">
                {serverTypeOptions.map((opt) => {
                  const active = newServer.type === opt.id;
                  return (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => handleTypeChange(opt.id)}
                      className={cn(
                        'flex flex-col items-center gap-1 border p-3 text-center transition-colors',
                        active ? 'border-primary bg-primary/10' : 'border-border hover:bg-muted'
                      )}
                    >
                      {serverIcon(opt.id, 20, active ? 'text-primary' : 'text-muted-foreground')}
                      <span className={cn('text-xs font-medium', active && 'text-primary')}>{typeLabel(opt.id)}</span>
                    </button>
                  );
                })}
              </div>
            </Field>

            <div className="grid grid-cols-2 gap-4">
              <Field label={t('nameRequired')}>
                <Input
                  type="text"
                  value={newServer.name}
                  onChange={(e) => setNewServer({ ...newServer, name: e.target.value })}
                  placeholder={t('namePlaceholder')}
                />
              </Field>
              <Field label={t('endpointRequired')}>
                <Input
                  type="text"
                  value={newServer.endpoint}
                  onChange={(e) => setNewServer({ ...newServer, endpoint: e.target.value })}
                  placeholder="http://localhost:11434"
                  dir="ltr"
                  className="font-mono"
                />
              </Field>
            </div>

            <Field label={tc('description')}>
              <Input
                type="text"
                value={newServer.description}
                onChange={(e) => setNewServer({ ...newServer, description: e.target.value })}
                placeholder={t('descriptionPlaceholder')}
              />
            </Field>

            <Field label={t('apiKeyOptional')}>
              <Input
                type="password"
                value={newServer.apiKey}
                onChange={(e) => setNewServer({ ...newServer, apiKey: e.target.value })}
                placeholder={t('apiKeyPlaceholder')}
              />
            </Field>

            <div className="grid grid-cols-2 gap-4">
              <Field label={t('healthPathOptional')}>
                <Input
                  type="text"
                  value={newServer.healthPath}
                  onChange={(e) => setNewServer({ ...newServer, healthPath: e.target.value })}
                  placeholder={t('example', { path: '/health' })}
                  dir="ltr"
                  className="font-mono"
                />
              </Field>
              <Field label={t('modelsPathOptional')}>
                <Input
                  type="text"
                  value={newServer.modelsPath}
                  onChange={(e) => setNewServer({ ...newServer, modelsPath: e.target.value })}
                  placeholder={t('example', { path: '/api/v1/models' })}
                  dir="ltr"
                  className="font-mono"
                />
              </Field>
            </div>

            <div className="flex justify-end gap-2">
              <Button
                variant="secondary"
                onClick={() => {
                  setShowAddForm(false);
                  resetNewServer();
                }}
              >
                {tc('cancel')}
              </Button>
              <Button onClick={handleAdd} disabled={!newServer.name.trim() || !newServer.endpoint.trim()}>
                {t('add')}
              </Button>
            </div>
          </div>
        </Card>
      )}

      {servers.length === 0 ? (
        <EmptyState framed
          icon={<Server size={40} className="opacity-40" />}
          title={t('emptyTitle')}
          description={t('emptyDescription')}
        />
      ) : (
        <div className="space-y-4">
        <SettingsTableToolbar
          search={searchQuery}
          onSearchChange={setSearchQuery}
          searchPlaceholder={t('search')}
          filters={
            <>
              <SettingsFilterSelect
                label={tc('type')}
                value={typeFilter}
                onChange={setTypeFilter}
                options={[
                  { value: 'all', label: t('allTypes') },
                  ...serverTypeOptions.map((opt) => ({ value: opt.id, label: typeLabel(opt.id) })),
                  ...savedOnlyTypes.map((type) => ({ value: type, label: typeLabel(type) })),
                ]}
              />
              <SettingsFilterSelect
                label={t('health')}
                value={healthFilter}
                onChange={setHealthFilter}
                options={[
                  { value: 'all', label: t('allHealth') },
                  ...SERVER_STATUSES.map((status) => ({
                    value: status,
                    label: t(`status.${status}`),
                  })),
                ]}
              />
              <SettingsFilterSelect
                label={tc('enabled')}
                value={enabledFilter}
                onChange={setEnabledFilter}
                options={[
                  { value: 'all', label: t('enabledAndDisabled') },
                  { value: 'enabled', label: tc('enabled') },
                  { value: 'disabled', label: tc('disabled') },
                ]}
              />
            </>
          }
          meta={t('meta', {
            filtered: String(filteredServers.length !== servers.length),
            shown: filteredServers.length,
            total: servers.length,
            online: onlineCount,
            enabled: enabledCount,
          })}
        />
        <div className={settingsTable.wrapper}>
          <table className={settingsTable.table}>
            <thead>
              <tr className={settingsTable.headRow}>
                <th className={settingsTable.th}>{t('server')}</th>
                <th className={cn(settingsTable.th, 'w-24')}>{tc('type')}</th>
                <th className={settingsTable.th}>{t('endpoint')}</th>
                <th className={cn(settingsTable.th, 'w-28')}>{tc('status')}</th>
                <th className={cn(settingsTable.th, 'w-24')}>{tc('enabled')}</th>
                <th className={cn(settingsTable.th, 'w-40')}>
                  <span className="sr-only">{tc('actions')}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {filteredServers.length === 0 && (
                <tr>
                  <td colSpan={6} className="p-8 text-center text-muted-foreground">
                    {t('noMatch')}
                  </td>
                </tr>
              )}
              {paged.pageRows.map((server) => (
                <tr key={server.id} data-server={server.id} className={settingsTable.row}>
                  {editingId === server.id ? (
                    <td className={settingsTable.td} colSpan={6}>
                      <div className="space-y-3">
                        <div className="grid grid-cols-2 gap-3">
                          <Field label={tc('name')}>
                            <Input
                              type="text"
                              value={editForm.name}
                              onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
                              placeholder={tc('name')}
                            />
                          </Field>
                          <Field label={t('endpoint')}>
                            <Input
                              type="text"
                              value={editForm.endpoint}
                              onChange={(e) => setEditForm({ ...editForm, endpoint: e.target.value })}
                              placeholder={t('endpoint')}
                              dir="ltr"
                              className="font-mono"
                            />
                          </Field>
                        </div>
                        <Field label={tc('description')}>
                          <Input
                            type="text"
                            value={editForm.description}
                            onChange={(e) => setEditForm({ ...editForm, description: e.target.value })}
                            placeholder={t('descriptionOptional')}
                          />
                        </Field>
                        <div className="grid grid-cols-3 gap-3">
                          <Field label={t('apiKey')}>
                            <Input
                              type="password"
                              value={editForm.apiKey}
                              onChange={(e) => setEditForm({ ...editForm, apiKey: e.target.value })}
                              placeholder={tc('optional')}
                            />
                          </Field>
                          <Field label={t('healthPath')}>
                            <Input
                              type="text"
                              value={editForm.healthPath}
                              onChange={(e) => setEditForm({ ...editForm, healthPath: e.target.value })}
                              placeholder={t('example', { path: '/health' })}
                              dir="ltr"
                              className="font-mono"
                            />
                          </Field>
                          <Field label={t('modelsPath')}>
                            <Input
                              type="text"
                              value={editForm.modelsPath}
                              onChange={(e) => setEditForm({ ...editForm, modelsPath: e.target.value })}
                              placeholder={t('example', { path: '/api/v1/models' })}
                              dir="ltr"
                              className="font-mono"
                            />
                          </Field>
                        </div>
                        <div className="flex items-center justify-between">
                          <Checkbox
                            checked={server.enabled}
                            onCheckedChange={() => toggleServer(server.id)}
                            label={tc('enabled')}
                          />
                          <div className="flex items-center gap-2">
                            <Button variant="secondary" onClick={handleCancelEdit}>
                              {tc('cancel')}
                            </Button>
                            <Button
                              onClick={handleSaveEdit}
                              disabled={!editForm.name.trim() || !editForm.endpoint.trim()}
                            >
                              {tc('save')}
                            </Button>
                          </div>
                        </div>
                      </div>
                    </td>
                  ) : (
                    <>
                      <td className={settingsTable.td}>
                        <div className="flex items-center gap-3">
                          <div className="flex h-9 w-9 items-center justify-center bg-muted">
                            {serverIcon(server.type, 18)}
                          </div>
                          <div>
                            <span className="font-medium">{server.name}</span>
                            {server.description && (
                              <p dir="auto" className="text-xs text-muted-foreground own-direction">{server.description}</p>
                            )}
                          </div>
                        </div>
                      </td>
                      <td className={cn(settingsTable.td, 'text-muted-foreground')}>
                        {typeLabel(server.type)}
                      </td>
                      <td className={settingsTable.td}>
                        <code className="bg-muted px-2 py-1 font-mono text-xs">{server.endpoint}</code>
                      </td>
                      <td className={settingsTable.td}>
                        <div className={cn('flex items-center gap-2', statusColors[server.status])}>
                          {server.status === 'checking' ? (
                            <Loader2 size={14} className="animate-spin" />
                          ) : server.status === 'online' ? (
                            <Wifi size={14} />
                          ) : server.status === 'offline' ? (
                            <WifiOff size={14} />
                          ) : (
                            <Circle size={14} />
                          )}
                          <span className="text-xs">{t(`status.${server.status}`)}</span>
                        </div>
                      </td>
                      <td className={settingsTable.td}>
                        <Checkbox
                          checked={server.enabled}
                          onCheckedChange={() => toggleServer(server.id)}
                          aria-label={t('toggle', { enabled: String(server.enabled) })}
                          title={t('toggle', { enabled: String(server.enabled) })}
                        />
                      </td>
                      <td className={settingsTable.td}>
                        <div className="flex items-center justify-end gap-1">
                          <Button
                            variant="ghost"
                            size="icon"
                            onClick={() => handleCheckOne(server.id)}
                            disabled={server.status === 'checking'}
                            title={t('checkStatus')}
                          >
                            <RefreshCw size={14} className={cn(server.status === 'checking' && 'animate-spin')} />
                          </Button>
                          <Button variant="ghost" size="icon" onClick={() => handleEdit(server)} title={tc('edit')}>
                            <Pencil size={14} />
                          </Button>
                          <a
                            href={server.endpoint}
                            target="_blank"
                            rel="noopener noreferrer"
                            className={buttonVariants({ variant: 'ghost', size: 'icon' })}
                            title={t('openEndpoint')}
                          >
                            <ExternalLink size={14} />
                          </a>
                          <Button
                            variant="destructive-ghost"
                            size="icon"
                            onClick={() => void handleDelete(server.id)}
                            title={tc('delete')}
                          >
                            <Trash2 size={14} />
                          </Button>
                        </div>
                      </td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <TablePager total={filteredServers.length} paged={paged} />
        </div>
      )}

      <Card title={t('supportedTypes')}>
        <div className="grid grid-cols-2 gap-3 text-sm">
          {serverTypeOptions.map((opt) => (
            <div key={opt.id} className="flex items-start gap-2">
              <div className="mt-0.5 flex h-5 w-5 items-center justify-center bg-muted">{serverIcon(opt.id, 12)}</div>
              <div>
                <p className="font-medium">{typeLabel(opt.id)}</p>
                <p className="text-xs text-muted-foreground">{t(`types.${opt.id}`)}</p>
              </div>
            </div>
          ))}
        </div>
      </Card>
      {confirmDialog}
    </div>
  );
}
