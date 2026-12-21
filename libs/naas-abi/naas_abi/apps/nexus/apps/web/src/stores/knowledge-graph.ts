'use client';

import { useWorkspaceStore } from '@/stores/workspace';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import type { SparqlStep } from '@/lib/sparql-steps';
import { authFetch } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';

// Node types
export interface GraphNode {
  id: string;
  label: string;
  type: string; // References ontology entity type
  properties: Record<string, unknown>;
  x?: number;
  y?: number;
  color?: string;
  size?: number;
}

// Edge types
export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  type: string; // References ontology relationship type
  label?: string;
  properties?: Record<string, unknown>;
  weight?: number;
}

// Named Graph - a collection of nodes and edges with a context
export interface NamedGraph {
  id: string;
  name: string;
  description?: string;
  icon?: string;
  color?: string;
  nodeCount: number;
  edgeCount: number;
  createdAt: Date;
  updatedAt: Date;
}

// View types for exploring the graph
export type GraphViewType = 'overview' | 'entities' | 'table' | 'sparql' | 'individuals';

export interface GraphTripleFilter {
  subject_uri: string;
  predicate_uri: string;
  object_uri: string;
}

export interface DiscoveryViewState {
  classUris: string[];
  propertyUris: string[];
  relationUris: string[];
  search: string;
  selectedInstanceUris: string[];
  selectedRelationRowKeys: string[];
  sparqlSteps?: SparqlStep[];
}

export interface NetworkViewState {
  graphUri?: string;
  selectedClassIds: string[];
  selectedPropUris: Record<string, string[]>;
  activeBuckets: string[];
  hiddenNodeIds: string[];
}

/** Dispatched when the user selects a graph in the sidebar to open Network explorer. */
export const GRAPH_NETWORK_RESET_EVENT = 'graph-network-reset';

export interface GraphView {
  id: string;
  name: string;
  scope?: 'workspace' | 'user' | 'personal';
  visibility?: 'workspace' | 'personal';
  userId?: string;
  type: GraphViewType;
  kind?: 'network' | 'filter';
  viewType?: string;
  graphId?: string;
  graphUri?: string;
  graphIds?: string[];
  query?: string;
  filters?: GraphTripleFilter[];
  discovery?: DiscoveryViewState;
  network?: NetworkViewState;
  layout?: 'force' | 'hierarchical' | 'circular' | 'grid';
  createdAt: Date;
}

// Saved queries
export interface SavedQuery {
  id: string;
  name: string;
  description?: string;
  query: string;
  language: 'sparql' | 'cypher' | 'natural';
  graphId?: string;
  results?: number;
  lastRun?: Date;
  createdAt: Date;
}

// Graph statistics
export interface GraphStatistics {
  totalNodes: number;
  totalEdges: number;
  nodesByType: Record<string, number>;
  edgesByType: Record<string, number>;
  avgDegree: number;
  density: number;
  connectedComponents: number;
}

interface KnowledgeGraphState {
  // Named graphs
  graphs: NamedGraph[];
  selectedGraphId: string | null;
  visibleGraphIds: string[]; // Graphs currently visible in the view
  
  // Nodes and edges for current graph
  nodes: GraphNode[];
  edges: GraphEdge[];
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  
  // Views
  views: GraphView[];
  activeViewType: GraphViewType;
  activeSavedViewId: string | null;
  
  // Queries
  queries: SavedQuery[];
  currentQuery: string;
  queryResults: GraphNode[];
  
  // UI State
  loading: boolean;
  error: string | null;
  zoomLevel: number;

  /** Bumped by clearCache so data pages can re-fetch after a cache wipe. */
  cacheRefreshKey: number;
  /** Clear backend graph caches (KPIs, network schema, BFO buckets) and trigger a refresh. */
  clearCache: () => Promise<void>;

  // Actions - Graphs
  createGraph: (name: string, description?: string) => NamedGraph;
  deleteGraph: (id: string) => void;
  selectGraph: (id: string | null) => void;
  updateGraph: (id: string, updates: Partial<NamedGraph>) => void;
  toggleGraphVisibility: (id: string) => void;
  setVisibleGraphs: (ids: string[]) => void;
  
  // Actions - Nodes
  addNode: (node: Omit<GraphNode, 'id'>) => GraphNode;
  updateNode: (id: string, updates: Partial<GraphNode>) => void;
  deleteNode: (id: string) => void;
  selectNode: (id: string | null) => void;
  
  // Actions - Edges
  addEdge: (edge: Omit<GraphEdge, 'id'>) => GraphEdge;
  updateEdge: (id: string, updates: Partial<GraphEdge>) => void;
  deleteEdge: (id: string) => void;
  selectEdge: (id: string | null) => void;
  
  // Actions - Views
  createView: (name: string, type: GraphViewType) => GraphView;
  createSavedView: (name: string, graphIds: string[], filters: GraphTripleFilter[]) => GraphView;
  updateSavedView: (id: string, updates: Partial<GraphView>) => void;
  deleteView: (id: string) => void;
  setViews: (views: GraphView[]) => void;
  setActiveViewType: (type: GraphViewType) => void;
  setActiveSavedView: (id: string | null) => void;
  
  // Actions - Queries
  saveQuery: (name: string, query: string, language: SavedQuery['language']) => SavedQuery;
  deleteQuery: (id: string) => void;
  runQuery: (query: string) => Promise<GraphNode[]>;
  setCurrentQuery: (query: string) => void;
  
  // Actions - UI
  setZoomLevel: (level: number) => void;
  
  // Computed
  getStatistics: () => GraphStatistics;
  
  // Demo data
  loadAviationDemo: () => void;
  clearCurrentGraph: () => void;
}

export const useKnowledgeGraphStore = create<KnowledgeGraphState>()(
  persist(
    (set, get) => ({
      graphs: [],
      selectedGraphId: null,
      visibleGraphIds: [],
      nodes: [],
      edges: [],
      selectedNodeId: null,
      selectedEdgeId: null,
      views: [],
      activeViewType: 'overview',
      activeSavedViewId: null,
      queries: [],
      currentQuery: '',
      queryResults: [],
      loading: false,
      error: null,
      zoomLevel: 1,
      cacheRefreshKey: 0,

      clearCache: async () => {
        try {
          const workspaceId = useWorkspaceStore.getState().currentWorkspaceId;
          if (!workspaceId) return;
          await authFetch(`${getApiUrl()}/api/graph/cache/clear?workspace_id=${encodeURIComponent(workspaceId)}`, { method: 'POST' });
        } catch (err) {
          console.error('Failed to clear graph cache:', err);
        }
        set((state) => ({ cacheRefreshKey: state.cacheRefreshKey + 1 }));
      },

      // Graph actions
      createGraph: (name, description) => {
        const newGraph: NamedGraph = {
          id: `graph-${Date.now()}`,
          name,
          description,
          nodeCount: 0,
          edgeCount: 0,
          createdAt: new Date(),
          updatedAt: new Date(),
        };
        set((state) => ({ 
          graphs: [...state.graphs, newGraph],
          selectedGraphId: newGraph.id,
        }));
        return newGraph;
      },

      deleteGraph: (id) => {
        set((state) => ({
          graphs: state.graphs.filter((g) => g.id !== id),
          selectedGraphId: state.selectedGraphId === id ? null : state.selectedGraphId,
          // Also clear nodes/edges if this was the selected graph
          nodes: state.selectedGraphId === id ? [] : state.nodes,
          edges: state.selectedGraphId === id ? [] : state.edges,
        }));
      },

      selectGraph: (id) => {
        set({ selectedGraphId: id });
        // TODO: Load nodes/edges for this graph from backend
      },

      updateGraph: (id, updates) => {
        set((state) => ({
          graphs: state.graphs.map((g) =>
            g.id === id ? { ...g, ...updates, updatedAt: new Date() } : g
          ),
        }));
      },

      toggleGraphVisibility: (id) => {
        set((state) => {
          const isVisible = state.visibleGraphIds.includes(id);
          return {
            visibleGraphIds: isVisible
              ? state.visibleGraphIds.filter((gid) => gid !== id)
              : [...state.visibleGraphIds, id],
          };
        });
      },

      setVisibleGraphs: (ids) => {
        set({ visibleGraphIds: ids });
      },

      // Node actions
      addNode: (nodeData) => {
        const node: GraphNode = {
          id: `node-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`,
          ...nodeData,
        };
        set((state) => {
          const newNodes = [...state.nodes, node];
          // Update graph node count
          if (state.selectedGraphId) {
            const graphs = state.graphs.map((g) =>
              g.id === state.selectedGraphId
                ? { ...g, nodeCount: newNodes.length, updatedAt: new Date() }
                : g
            );
            return { nodes: newNodes, graphs };
          }
          return { nodes: newNodes };
        });
        return node;
      },

      updateNode: (id, updates) => {
        set((state) => ({
          nodes: state.nodes.map((n) => (n.id === id ? { ...n, ...updates } : n)),
        }));
      },

      deleteNode: (id) => {
        set((state) => {
          const newNodes = state.nodes.filter((n) => n.id !== id);
          const newEdges = state.edges.filter((e) => e.source !== id && e.target !== id);
          // Update graph counts
          if (state.selectedGraphId) {
            const graphs = state.graphs.map((g) =>
              g.id === state.selectedGraphId
                ? { ...g, nodeCount: newNodes.length, edgeCount: newEdges.length, updatedAt: new Date() }
                : g
            );
            return { 
              nodes: newNodes, 
              edges: newEdges, 
              graphs,
              selectedNodeId: state.selectedNodeId === id ? null : state.selectedNodeId,
            };
          }
          return { nodes: newNodes, edges: newEdges };
        });
      },

      selectNode: (id) => set({ selectedNodeId: id, selectedEdgeId: null }),

      // Edge actions
      addEdge: (edgeData) => {
        const edge: GraphEdge = {
          id: `edge-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`,
          ...edgeData,
        };
        set((state) => {
          const newEdges = [...state.edges, edge];
          if (state.selectedGraphId) {
            const graphs = state.graphs.map((g) =>
              g.id === state.selectedGraphId
                ? { ...g, edgeCount: newEdges.length, updatedAt: new Date() }
                : g
            );
            return { edges: newEdges, graphs };
          }
          return { edges: newEdges };
        });
        return edge;
      },

      updateEdge: (id, updates) => {
        set((state) => ({
          edges: state.edges.map((e) => (e.id === id ? { ...e, ...updates } : e)),
        }));
      },

      deleteEdge: (id) => {
        set((state) => {
          const newEdges = state.edges.filter((e) => e.id !== id);
          if (state.selectedGraphId) {
            const graphs = state.graphs.map((g) =>
              g.id === state.selectedGraphId
                ? { ...g, edgeCount: newEdges.length, updatedAt: new Date() }
                : g
            );
            return { 
              edges: newEdges, 
              graphs,
              selectedEdgeId: state.selectedEdgeId === id ? null : state.selectedEdgeId,
            };
          }
          return { edges: newEdges };
        });
      },

      selectEdge: (id) => set({ selectedEdgeId: id, selectedNodeId: null }),

      // View actions
      createView: (name, type) => {
        const view: GraphView = {
          id: `view-${Date.now()}`,
          name,
          type,
          graphId: get().selectedGraphId || undefined,
          createdAt: new Date(),
        };
        set((state) => ({ views: [...state.views, view] }));
        return view;
      },
      createSavedView: (name, graphIds, filters) => {
        const view: GraphView = {
          id: `view-${Date.now()}`,
          name,
          type: 'entities',
          graphIds,
          filters,
          createdAt: new Date(),
        };
        set((state) => ({
          views: [...state.views, view],
          activeSavedViewId: view.id,
        }));
        return view;
      },
      updateSavedView: (id, updates) => {
        set((state) => ({
          views: state.views.map((view) => (view.id === id ? { ...view, ...updates } : view)),
        }));
      },

      deleteView: (id) => {
        set((state) => ({
          views: state.views.filter((v) => v.id !== id),
          activeSavedViewId: state.activeSavedViewId === id ? null : state.activeSavedViewId,
        }));
      },
      setViews: (views) => {
        set((state) => {
          const activeStillExists = state.activeSavedViewId
            ? views.some((view) => view.id === state.activeSavedViewId)
            : true;
          return {
            views,
            activeSavedViewId: activeStillExists ? state.activeSavedViewId : null,
          };
        });
      },

      setActiveViewType: (type) => set({ activeViewType: type }),
      setActiveSavedView: (id) => set({ activeSavedViewId: id }),

      // Query actions
      saveQuery: (name, query, language) => {
        const savedQuery: SavedQuery = {
          id: `query-${Date.now()}`,
          name,
          query,
          language,
          graphId: get().selectedGraphId || undefined,
          createdAt: new Date(),
        };
        set((state) => ({ queries: [...state.queries, savedQuery] }));
        return savedQuery;
      },

      deleteQuery: (id) => {
        set((state) => ({ queries: state.queries.filter((q) => q.id !== id) }));
      },

      runQuery: async (query) => {
        set({ loading: true, currentQuery: query });
        // TODO: Implement actual query execution
        // For now, return filtered nodes based on simple pattern matching
        const { nodes } = get();
        const results = nodes.filter((n) =>
          n.label.toLowerCase().includes(query.toLowerCase()) ||
          n.type.toLowerCase().includes(query.toLowerCase())
        );
        set({ queryResults: results, loading: false });
        return results;
      },

      setCurrentQuery: (query) => set({ currentQuery: query }),

      // UI actions
      setZoomLevel: (level) => set({ zoomLevel: Math.max(0.1, Math.min(3, level)) }),

      // Computed statistics
      getStatistics: () => {
        const { nodes, edges } = get();
        
        const nodesByType: Record<string, number> = {};
        nodes.forEach((n) => {
          nodesByType[n.type] = (nodesByType[n.type] || 0) + 1;
        });

        const edgesByType: Record<string, number> = {};
        edges.forEach((e) => {
          edgesByType[e.type] = (edgesByType[e.type] || 0) + 1;
        });

        const totalNodes = nodes.length;
        const totalEdges = edges.length;
        const avgDegree = totalNodes > 0 ? (2 * totalEdges) / totalNodes : 0;
        const maxPossibleEdges = (totalNodes * (totalNodes - 1)) / 2;
        const density = maxPossibleEdges > 0 ? totalEdges / maxPossibleEdges : 0;

        return {
          totalNodes,
          totalEdges,
          nodesByType,
          edgesByType,
          avgDegree,
          density,
          connectedComponents: 1, // TODO: Implement proper algorithm
        };
      },

      // Clear current graph data
      clearCurrentGraph: () => {
        set({ nodes: [], edges: [], selectedNodeId: null, selectedEdgeId: null });
        const { selectedGraphId, graphs } = get();
        if (selectedGraphId) {
          set({
            graphs: graphs.map((g) =>
              g.id === selectedGraphId
                ? { ...g, nodeCount: 0, edgeCount: 0, updatedAt: new Date() }
                : g
            ),
          });
        }
      },

      // (Deprecated) Aviation Demo - keep callable but no-op to avoid legacy graphs
      loadAviationDemo: () => {
        console.warn('loadAviationDemo is deprecated and disabled. Use workspace Person/Organization graphs.');
      },
    }),
    {
      name: 'nexus-knowledge-graph',
      partialize: (state) => ({
        graphs: state.graphs,
        views: state.views,
        activeSavedViewId: state.activeSavedViewId,
        queries: state.queries,
        selectedGraphId: state.selectedGraphId,
      }),
    }
  )
);
