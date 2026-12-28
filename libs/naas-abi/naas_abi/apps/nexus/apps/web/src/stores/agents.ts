import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { toast } from '@/components/ui/toast';
import { createDeferredStorage } from '@/lib/deferred-storage';
import {
  defineResource,
  hasFreshResource,
  pathUnder,
  primeResource,
  readResource,
  resourceEpoch,
  useResourceCache,
} from '@/lib/resource-cache';

export interface AgentTool {
  id: string;
  name: string;
  description: string;
  category: 'knowledge' | 'actions' | 'integrations';
  enabled: boolean;
}

// Agent capabilities (separate from tools)
export interface AgentCapabilities {
  memory: boolean;      // Long-term memory across conversations
  reasoning: boolean;   // Chain of thought / show reasoning
  vision: boolean;      // Image and screenshot analysis
}

export const DEFAULT_CAPABILITIES: AgentCapabilities = {
  memory: true,
  reasoning: false,
  vision: false,
};

// Intent mapping types
export type IntentMappingType = 'text' | 'tool' | 'agent';

export interface IntentMapping {
  id: string;
  intent: string;           // Free text describing the intent
  type: IntentMappingType;  // What to map to
  target: string;           // Tool ID, Agent ID, or text response (depending on type)
}

// Available tools that agents can use
export const AVAILABLE_TOOLS: Omit<AgentTool, 'enabled'>[] = [
  // Knowledge tools
  { id: 'search_knowledge', name: 'Search Knowledge Graph', description: 'Query entities and relationships in the knowledge graph', category: 'knowledge' },
  { id: 'search_files', name: 'Search Files', description: 'Search through uploaded files and documents', category: 'knowledge' },
  { id: 'search_web', name: 'Web Search', description: 'Search the web for real-time information', category: 'knowledge' },
  { id: 'read_ontology', name: 'Read Ontology', description: 'Access ontology definitions and schemas', category: 'knowledge' },
  
  // Action tools
  { id: 'create_entity', name: 'Create Entity', description: 'Create new entities in the knowledge graph', category: 'actions' },
  { id: 'update_entity', name: 'Update Entity', description: 'Modify existing entities', category: 'actions' },
  { id: 'create_file', name: 'Create File', description: 'Create new files in the workspace', category: 'actions' },
  { id: 'execute_code', name: 'Execute Code', description: 'Run code in a sandboxed environment', category: 'actions' },
  
  // Integration tools
  { id: 'send_email', name: 'Send Email', description: 'Send emails on behalf of the user', category: 'integrations' },
  { id: 'calendar_access', name: 'Calendar Access', description: 'Read and create calendar events', category: 'integrations' },
  { id: 'api_calls', name: 'API Calls', description: 'Make HTTP requests to external APIs', category: 'integrations' },
];

export interface Agent {
  id: string;
  name: string;
  description: string;
  class_name?: string | null; // e.g. "naas_abi.agents/AbiAgent"
  icon: 'user' | 'bot' | 'cpu' | 'brain' | 'sparkles' | 'zap' | 'target' | 'search';
  systemPrompt: string;
  providerId: string | null; // DEPRECATED: Legacy 1:1 mapping to a provider config
  provider: string | null; // Provider name (xai, openai, anthropic, etc.)
  modelId: string | null; // Model ID (grok-beta, gpt-4o, claude-3-5-sonnet, etc.)
  resolvedModelId?: string | null; // Effective model resolved by the backend (catalog/registry default when modelId is unset)
  modelIds?: string[]; // Chat models the agent class can load
  logoUrl: string | null; // URL to agent/provider logo
  suggestions?: Array<{ label: string; value: string }>; // Optional class-level prompt suggestions
  tools: string[]; // Array of enabled tool IDs
  capabilities: AgentCapabilities; // Agent capabilities (memory, reasoning, vision)
  intentMappings: IntentMapping[]; // Intent to action mappings
  isDefault: boolean; // Workspace's default agent for new chats — at most one per workspace
  createdAt: Date;
  updatedAt: Date;
}

// Re-fetch agents at most once every 5 minutes per workspace
const AGENTS_CACHE_TTL_MS = 5 * 60 * 1000;

/** Agent settings reconcile a roster older than this; the chat pane once per session. */
export const SETTINGS_RECONCILE_MS = AGENTS_CACHE_TTL_MS;

/**
 * A workspace's roster as the API answers it (`GET /api/agents/?workspace_id=`, or the
 * reconciliation's answer, which is the same list): the store keeps the agents it shows,
 * an agent's settings page reads the service fields from here, so both show one answer.
 * Memory only; changed by any agent, provider or secret change.
 */
export const AGENT_ROSTER = defineResource<{ workspaceId: string }>({
  name: 'agent-roster',
  ttlMs: AGENTS_CACHE_TTL_MS,
  key: ({ workspaceId }) => workspaceId,
  backendCache: false,
  invalidatedBy: (path) =>
    (pathUnder(path, '/api/agents') && path !== '/api/agents/sync') ||
    pathUnder(path, '/api/providers') ||
    pathUnder(path, '/api/secrets'),
});

/**
 * When a workspace was last reconciled (and roster read), with the resource cache's
 * epoch then: a new session, an IAM change or Reload starts a new epoch, and what was
 * done before it no longer counts. An undefined epoch was recorded before the session
 * was known (or comes from the browser's storage) and counts within its age.
 */
type Mark = { at: number; epoch: number | undefined };
const syncedWorkspaces = new Map<string, Mark>();
const rosterMarks = new Map<string, Mark>();

function mark(): Mark {
  const epoch = resourceEpoch();
  return { at: Date.now(), epoch: useResourceCache.getState().session === null ? undefined : epoch };
}

function markHolds(entry: Mark | undefined, withinMs: number): boolean {
  if (!entry || Date.now() - entry.at >= withinMs) return false;
  return entry.epoch === undefined || entry.epoch === resourceEpoch();
}

/** Forget every reconciliation (Reload): the next settings visit reconciles again. */
export function forgetAgentsSync(): void {
  syncedWorkspaces.clear();
  rosterMarks.clear();
}

/** Reconcile the roster at most once per workspace within `withinMs` (the chat pane:
 * once per session; agent settings: `SETTINGS_RECONCILE_MS`).
 *
 * The pane binds each section's office agent, so it needs agents added to the
 * config roster since the last sync. A plain GET would miss them. Syncing
 * once, not on every navigation, keeps /agents/sync off the Apps load path.
 * A reconciliation still in flight is awaited, not sent again.
 */
export async function ensureAgentsSynced(workspaceId: string, withinMs = Infinity): Promise<void> {
  if (!workspaceId) return;
  if (markHolds(syncedWorkspaces.get(workspaceId), withinMs)) {
    await agentsInFlight.get(`${workspaceId}:sync`);
    return;
  }
  await useAgentsStore.getState().fetchAgents(workspaceId, true);
}

const rosterUrl = async (workspaceId: string) => {
  const { getApiUrl } = await import('@/lib/config');
  return `${getApiUrl()}/api/agents/?workspace_id=${workspaceId}`;
};

/** The roster read through the resource cache (one request for every caller). */
function readRosterResponse(workspaceId: string): Promise<Response> {
  return readResource(AGENT_ROSTER, { workspaceId }, async () => {
    const { authFetch } = await import('./auth');
    return authFetch(await rosterUrl(workspaceId), {}, { settingsCache: AGENT_ROSTER.backendCache });
  });
}

/**
 * The roster as the API answers it, for an agent's settings page: reconciled within
 * `reconcileWithinMs`, the same answer the store shows (read once if it is not held).
 */
export async function readAgentRoster(
  workspaceId: string,
  reconcileWithinMs = SETTINGS_RECONCILE_MS,
): Promise<unknown[]> {
  await ensureAgentsSynced(workspaceId, reconcileWithinMs);
  await useAgentsStore
    .getState()
    .fetchAgents(workspaceId, false, { reread: !hasFreshResource(AGENT_ROSTER, { workspaceId }) });
  const response = await readRosterResponse(workspaceId);
  if (!response.ok) throw new Error(`Failed to load agents (HTTP ${response.status})`);
  const data: unknown = await response.json();
  return Array.isArray(data) ? data : [];
}

/** The roster calls in flight, per workspace: `sync` (POST /agents/sync) and `get`. */
const agentsInFlight = new Map<string, Promise<void>>();

/**
 * One roster call per workspace at a time. A second caller (a remount, React's
 * StrictMode double effect, the next route while the first answer is slow) waits for
 * the call in flight instead of sending another: a sync in flight also answers a
 * plain read, never the other way around.
 */
export function joinAgentsFetch(
  workspaceId: string,
  force: boolean,
  run: () => Promise<void>
): Promise<void> {
  const key = `${workspaceId}:${force ? 'sync' : 'get'}`;
  const running = agentsInFlight.get(`${workspaceId}:sync`) ?? agentsInFlight.get(key);
  if (running) return running;
  const call = run().finally(() => {
    if (agentsInFlight.get(key) === call) agentsInFlight.delete(key);
  });
  agentsInFlight.set(key, call);
  return call;
}

// Reserved type names that always appear in the type selector.
// "Default" is the workspace's default-chat agent (backend-backed via is_default).
// "Custom" is the neutral fallback when no override is set.
export const RESERVED_AGENT_TYPES = ['Default', 'Custom'] as const;

interface AgentsState {
  agents: Agent[];
  /** Workspace id of the agents in `agents`. */
  agentsWorkspaceId: string | null;
  /** Timestamp (ms) of the last successful fetch per workspaceId */
  lastFetchedAt: Record<string, number>;
  /** User-created agent type labels beyond the reserved ones, frontend-only. */
  customTypes: string[];
  /** Per-agent type override (agentId → type label). Ignored when isDefault is true. */
  agentTypeOverrides: Record<string, string>;

  // Actions
  addAgent: (agent: Omit<Agent, 'id' | 'isDefault' | 'createdAt' | 'updatedAt'>) => Promise<string>;
  updateAgent: (id: string, updates: Partial<Omit<Agent, 'id' | 'isDefault' | 'createdAt'>>) => Promise<void>;
  deleteAgent: (id: string) => Promise<void>;
  setDefaultAgent: (id: string) => Promise<void>; // Promote one agent as workspace default
  setAgentProvider: (agentId: string, providerId: string | null) => void;
  getAgent: (id: string) => Agent | undefined;
  resolveAgent: (id: string | undefined | null) => Agent | undefined;
  /**
   * `force`: reconcile (POST /agents/sync). Otherwise the roster is read when the one
   * held is older than 5 minutes, from another epoch, or `reread` is asked.
   */
  fetchAgents: (workspaceId: string, force?: boolean, options?: { reread?: boolean }) => Promise<void>;
  addCustomType: (name: string) => string | null;
  setAgentTypeOverride: (agentId: string, type: string | null) => void;

  // Auto-create agents from enabled providers
  syncAgentsFromProviders: (enabledProviderIds: string[], providerNames: Record<string, string>) => void;
}

const generateId = () => Math.random().toString(36).substring(2, 15);

// Default tools for each agent type
const DEFAULT_TOOLS = ['search_knowledge', 'search_files', 'read_ontology'];

const normalizeIntentType = (value: unknown): IntentMappingType => {
  if (typeof value !== 'string') return 'text';
  const normalized = value.toLowerCase();
  if (normalized === 'tool') return 'tool';
  if (normalized === 'agent') return 'agent';
  return 'text';
};

export const useAgentsStore = create<AgentsState>()(
  persist(
    (set, get) => ({
      agents: [],
      agentsWorkspaceId: null,
      lastFetchedAt: {},
      customTypes: [],
      agentTypeOverrides: {},

      fetchAgents: (workspaceId: string, force = false, { reread = false } = {}) => joinAgentsFetch(workspaceId, force, async () => {
        if (!workspaceId) return;
        // `agents` is one array. `lastFetchedAt` is per workspace, and both
        // are saved in the browser. Skip the fetch only when this id matches,
        // and the roster was read in this epoch (or before it was known).
        const sameWorkspace = get().agentsWorkspaceId === workspaceId;
        if (!force && !reread && sameWorkspace) {
          const lastFetched = get().lastFetchedAt[workspaceId];
          const hasCachedAgents = get().agents.length > 0;
          const rosterMark = rosterMarks.get(workspaceId);
          if (
            hasCachedAgents &&
            lastFetched &&
            Date.now() - lastFetched < AGENTS_CACHE_TTL_MS &&
            (rosterMark === undefined || markHolds(rosterMark, AGENTS_CACHE_TTL_MS))
          ) {
            return;
          }
        }
        if (!sameWorkspace) {
          // The roster held is another workspace's: what was read of this one goes with it, so a
          // page does not take an earlier read for this one while it is read again (#2064).
          const { [workspaceId]: _heldBefore, ...lastFetchedAt } = get().lastFetchedAt;
          set({ agents: [], agentsWorkspaceId: workspaceId, lastFetchedAt });
        }

        try {
          const { authFetch } = await import('./auth');
          const { getApiUrl } = await import('@/lib/config');
          const API_BASE = getApiUrl();

          // POST /sync when `force` (chat pane, agent settings). Otherwise GET
          // /agents — the API auto-reconciles when the workspace has no rows yet.
          // We still avoid POST on every Apps navigation to keep load off the API.
          const shouldSync = force;
          const started = mark();
          if (shouldSync) syncedWorkspaces.set(workspaceId, started);
          let response: Response;
          try {
            response = shouldSync
              ? await authFetch(`${API_BASE}/api/agents/sync?workspace_id=${workspaceId}`, {
                  method: 'POST',
                })
              : await readRosterResponse(workspaceId);
          } catch (err) {
            if (shouldSync && syncedWorkspaces.get(workspaceId) === started) syncedWorkspaces.delete(workspaceId);
            throw err;
          }
          if (!response.ok && shouldSync && syncedWorkspaces.get(workspaceId) === started) {
            syncedWorkspaces.delete(workspaceId);
          }
          if (response.ok) {
            const body = await response.text();
            // The reconciliation answers the roster: the settings page reads it from here.
            if (shouldSync && started.epoch !== undefined) {
              primeResource(AGENT_ROSTER, { workspaceId }, body, started.epoch);
            }
            const data = JSON.parse(body);
            // Guard against legacy rows where a NULL model column was stringified
            // to the literal "None"/"null" — treat those as unset so they don't
            // mask the backend-resolved model.
            const cleanModel = (v: unknown): string | null => {
              if (typeof v !== 'string') return null;
              const t = v.trim();
              return t && t.toLowerCase() !== 'none' && t.toLowerCase() !== 'null' ? t : null;
            };
            const formattedAgents: Agent[] = data.map((a: any) => ({
              id: a.id,
              name: a.name,
              description: a.description || '',
              class_name: a.class_name ?? undefined,
              icon: 'sparkles' as Agent['icon'],
              systemPrompt: a.system_prompt || '',
              providerId: cleanModel(a.model_id) || cleanModel(a.model) || null, // DEPRECATED: keep for backward compat
              provider: a.provider || null, // Provider name (xai, openai, etc.)
              modelId: cleanModel(a.model_id) || cleanModel(a.model) || null, // Model ID (grok-beta, gpt-4o, etc.)
              resolvedModelId: cleanModel(a.resolved_model_id) || null, // Backend-resolved effective model
              modelIds: Array.isArray(a.model_ids)
                ? a.model_ids.filter((id: unknown): id is string => typeof id === 'string' && id.trim().length > 0)
                : undefined,

              logoUrl: a.logo_url || null, // Logo URL from API
              suggestions: Array.isArray(a.suggestions)
                ? a.suggestions.filter(
                    (s: unknown): s is { label: string; value: string } =>
                      typeof s === 'object' &&
                      s !== null &&
                      typeof (s as { label?: unknown }).label === 'string' &&
                      typeof (s as { value?: unknown }).value === 'string'
                  )
                : undefined,
              tools: [],
              capabilities: { memory: false, reasoning: false, vision: false },
              intentMappings: Array.isArray(a.intents)
                ? a.intents
                    .filter((intent: unknown): intent is Record<string, unknown> => (
                      typeof intent === 'object' && intent !== null
                    ))
                    .map((intent: Record<string, unknown>, index: number): IntentMapping => ({
                      id: `${a.id}-intent-${index}`,
                      intent: typeof intent.intent_value === 'string' ? intent.intent_value : '',
                      type: normalizeIntentType(intent.intent_type),
                      target: typeof intent.intent_target === 'string' ? intent.intent_target : '',
                    }))
                : [],
              isDefault: a.is_default === true || a.is_default === 1,
              createdAt: new Date(a.created_at),
              updatedAt: new Date(a.updated_at),
            }));
            if (get().agentsWorkspaceId !== workspaceId) return;
            rosterMarks.set(workspaceId, started);
            set({
              agents: formattedAgents,
              agentsWorkspaceId: workspaceId,
              lastFetchedAt: { ...get().lastFetchedAt, [workspaceId]: Date.now() },
            });

            // Pick the best agent to surface in the chat UI.
            // Priority: workspace default → Abi → first listed (the API lists only usable agents).
            const { pickWorkspaceDefaultAgent } = await import(
              '@/lib/pick-workspace-default-agent'
            );

            const { useWorkspaceStore } = await import('./workspace');
            if (get().agentsWorkspaceId !== workspaceId) return;
            const ws = useWorkspaceStore.getState();
            // A roster answered after the person left its workspace selects
            // nothing: the pane would bind an agent of the workspace they left.
            if (ws.currentWorkspaceId !== workspaceId) return;
            const currentSelected = ws.selectedAgent;
            const preferred = pickWorkspaceDefaultAgent(formattedAgents);
            if (!preferred) return;
            const inRoster = (id: string) =>
              Boolean(id && formattedAgents.some((a) => a.id === id));

            if (!ws.agentExplicitlySelected || !inRoster(currentSelected)) {
              ws.setSelectedAgent(preferred.id);
            }

            // Right AI pane pins the workspace default unless the user picked
            // another agent still in this workspace. A leftover id from
            // another workspace must not stick.
            // On a feature section the pane prefers that feature's office
            // agent (Apps on /apps); an open item forces it, like a deck.
            // Route segment only for the office surfaces: a leftover slug
            // from the other one must not pin Documents on /slides or Slides
            // on /documents, and a slug like board-documents must not flip
            // the surface.
            const {
              appAgentRefForPane,
              featureOpenResource,
              getPaneSurfaceForPath,
              isFeatureOfficeAgent,
              routeWithSearch,
            } = await import('@/lib/feature-office-agents');
            const { officeSurfaceFromPath, pickPaneOfficeAgent } =
              await import('@/lib/pick-workspace-default-agent');
            const { pickPaneAgentForSurface } = await import('@/lib/feature-agent-pane');
            const { useFeaturePaneStore } = await import('./feature-pane');
            const routePath = typeof window === 'undefined' ? '' : window.location.pathname;
            const routeSurface = getPaneSurfaceForPath(routePath);
            const featurePaneResource = useFeaturePaneStore.getState().resource;
            const appAgentRef = appAgentRefForPane(routePath, featurePaneResource);
            const { onSlides, onDocuments } = officeSurfaceFromPath(routePath);
            if (
              onDocuments &&
              !force &&
              !formattedAgents.some((agent) => isFeatureOfficeAgent(agent, 'documents'))
            ) {
              await get().fetchAgents(workspaceId, true);
              return;
            }
            const featureItemOpen = Boolean(
              featureOpenResource(
                routeWithSearch(routePath, window.location.search),
                featurePaneResource,
              ),
            );
            const panePreferred =
              (onSlides || onDocuments
                ? pickPaneOfficeAgent(formattedAgents, { onSlides, onDocuments })
                : pickPaneAgentForSurface(formattedAgents, routeSurface, appAgentRef)) ??
              preferred;
            const currentPane = ws.paneAgent;
            if (
              onSlides ||
              onDocuments ||
              featureItemOpen ||
              !ws.paneAgentExplicitlySelected ||
              !inRoster(currentPane)
            ) {
              ws.setPaneAgent(panePreferred.id);
            }
          }
        } catch (error) {
          console.error('Failed to fetch agents:', error);
        }
      }),

      addAgent: async (agent) => {
        const id = generateId();
        const newAgent: Agent = {
          ...agent,
          id,
          isDefault: false,
          createdAt: new Date(),
          updatedAt: new Date(),
        };
        
        // Persist to backend
        try {
          const { authFetch } = await import('./auth');
          const { getApiUrl } = await import('@/lib/config');
          const API_BASE = getApiUrl();
          const { useWorkspaceStore } = await import('./workspace');
          const workspaceId = useWorkspaceStore.getState().currentWorkspaceId;
          
          if (workspaceId) {
            const response = await authFetch(`${API_BASE}/api/agents/`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                workspace_id: workspaceId,
                name: newAgent.name,
                description: newAgent.description,
                system_prompt: newAgent.systemPrompt,
                provider: newAgent.provider,
                model: newAgent.modelId,
                logo_url: newAgent.logoUrl,
              }),
            });
            
            if (response.ok) {
              const data = await response.json();
              newAgent.id = data.id; // Use server-generated ID
            }
          }
        } catch (error) {
          console.error('Failed to create agent on server:', error);
        }
        
        set((state) => ({
          agents: [...state.agents, newAgent],
        }));
        return newAgent.id;
      },

      updateAgent: async (id, updates) => {
        // Persist to backend
        try {
          const { authFetch } = await import('./auth');
          const { getApiUrl } = await import('@/lib/config');
          const API_BASE = getApiUrl();

          const agent = get().agents.find(a => a.id === id);
          if (agent) {
            const response = await authFetch(`${API_BASE}/api/agents/${id}`, {
              method: 'PATCH',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                name: updates.name,
                description: updates.description,
                system_prompt: updates.systemPrompt,
                provider: updates.provider,
                model: updates.modelId,
                logo_url: updates.logoUrl,
              }),
            });

            if (!response.ok) {
              console.error('Failed to update agent on server');
            }
          }
        } catch (error) {
          console.error('Failed to update agent on server:', error);
        }

        set((state) => ({
          agents: state.agents.map((a) =>
            a.id === id ? { ...a, ...updates, updatedAt: new Date() } : a
          ),
        }));
      },

      deleteAgent: async (id) => {
        // Persist to backend
        try {
          const { authFetch } = await import('./auth');
          const { getApiUrl } = await import('@/lib/config');
          const API_BASE = getApiUrl();

          const response = await authFetch(`${API_BASE}/api/agents/${id}`, {
            method: 'DELETE',
          });

          if (!response.ok) {
            console.error('Failed to delete agent on server');
          }
        } catch (error) {
          console.error('Failed to delete agent on server:', error);
        }

        set((state) => ({
          agents: state.agents.filter((a) => a.id !== id),
        }));
      },

      setDefaultAgent: async (id) => {
        const agent = get().agents.find(a => a.id === id);
        if (!agent) return;

        // Optimistic: flip locally first so the UI updates instantly.
        const previousState = get().agents;
        set((state) => ({
          agents: state.agents.map((a) => ({
            ...a,
            isDefault: a.id === id,
            updatedAt: a.id === id ? new Date() : a.updatedAt,
          })),
        }));

        try {
          const { authFetch } = await import('./auth');
          const { getApiUrl } = await import('@/lib/config');
          const API_BASE = getApiUrl();

          const response = await authFetch(`${API_BASE}/api/agents/${id}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ is_default: true }),
          });

          if (!response.ok) {
            console.error('Failed to set default agent on server');
            set({ agents: previousState });
            toast.error('Failed to set default agent');
            return;
          }

          // Sync selectedAgent in workspace store to the new default so the
          // next "New Chat" picks it up immediately.
          const { useWorkspaceStore } = await import('./workspace');
          useWorkspaceStore.getState().setSelectedAgent(id);
        } catch (error) {
          console.error('Failed to set default agent on server:', error);
          set({ agents: previousState });
          toast.error('Failed to set default agent', String(error));
        }
      },

      addCustomType: (name) => {
        const trimmed = name.trim();
        if (!trimmed) return null;
        const collides = (RESERVED_AGENT_TYPES as readonly string[]).some(
          (t) => t.toLowerCase() === trimmed.toLowerCase()
        );
        if (collides) return null;
        const existing = get().customTypes.find(
          (t) => t.toLowerCase() === trimmed.toLowerCase()
        );
        if (existing) return existing;
        set((state) => ({ customTypes: [...state.customTypes, trimmed] }));
        return trimmed;
      },

      setAgentTypeOverride: (agentId, type) => {
        set((state) => {
          const next = { ...state.agentTypeOverrides };
          if (!type || type === 'Custom') {
            delete next[agentId];
          } else {
            next[agentId] = type;
          }
          return { agentTypeOverrides: next };
        });
      },

      setAgentProvider: (agentId, providerId) => {
        set((state) => ({
          agents: state.agents.map((a) =>
            a.id === agentId ? { ...a, providerId, updatedAt: new Date() } : a
          ),
        }));
      },

      getAgent: (id) => {
        return get().agents.find((a) => a.id === id);
      },

      /** Resolve an agent id, falling back to workspace default when stale/missing. */
      resolveAgent: (id: string | undefined | null) => {
        if (!id) return undefined;
        const agents = get().agents;
        const direct = agents.find((a) => a.id === id);
        if (direct) return direct;
        return agents.find((a) => a.isDefault) ?? agents[0];
      },

      syncAgentsFromProviders: (enabledProviderIds, providerNames) => {
        set((state) => {
          // Get existing auto-created agents (non-default, with providerId that starts with the provider id)
          const existingAutoAgents = state.agents.filter(
            (a) => !a.isDefault && a.providerId && enabledProviderIds.includes(a.providerId)
          );
          const existingProviderIds = new Set(existingAutoAgents.map((a) => a.providerId));

          // Create agents for new enabled providers
          const newAgents: Agent[] = [];
          for (const providerId of enabledProviderIds) {
            if (!existingProviderIds.has(providerId)) {
              const providerName = providerNames[providerId] || providerId;
              newAgents.push({
                id: `agent-${providerId}`,
                name: providerName.replace('Cloudflare - ', '').replace('Ollama - ', ''),
                description: `Auto-created agent for ${providerName}`,
                icon: 'sparkles',
                systemPrompt: 'You are a helpful AI assistant.',
                providerId: providerId,
                provider: null,
                modelId: null,
                logoUrl: null,
                tools: DEFAULT_TOOLS,
                capabilities: { ...DEFAULT_CAPABILITIES },
                intentMappings: [],
                isDefault: false,
                createdAt: new Date(),
                updatedAt: new Date(),
              });
            }
          }

          // Keep default agents and agents with still-enabled providers
          const keptAgents = state.agents.filter(
            (a) => a.isDefault || !a.providerId || enabledProviderIds.includes(a.providerId)
          );

          return {
            agents: [...keptAgents, ...newAgents],
          };
        });
      },
    }),
    {
      name: 'nexus-agents',
      storage: createDeferredStorage(),
    }
  )
);
