'use client';

import React, { useState, useMemo, useCallback, useEffect } from 'react';
import Link from 'next/link';
import { MessageSquare, ChevronRight, MoreVertical, Edit2, Trash2, Star, Zap } from 'lucide-react';
import { useRouter, usePathname } from 'next/navigation';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useWorkspaceStore } from '@/stores/workspace';
import { useWorkspaceConversationSummaries } from '@/stores/conversation-list-selectors';
import { useAgentsStore } from '@/stores/agents';
import { useSkillsStore } from '@/stores/skills';
import { useAuthStore } from '@/stores/auth';
import { canDeleteSkill } from '@/lib/skill-permissions';
import { useWorkspaceAdministration } from '@/hooks/use-workspace-administration';
import { PrivateToPerson, usePrivateTo } from '@/components/view-as/private-to-person';
import { CollapsibleSection } from '@/components/shell/sidebar/collapsible-section';
import { SidebarNewItem } from '@/components/shell/sidebar/sidebar-new-item';
import { getWorkspacePath } from '@/components/shell/sidebar/utils';
import { newChatPath, NEW_CHAT_SLUG } from '@/app/workspace/[workspaceId]/chat/lib/chat-route';
import { AgentAvatar } from '@/components/chat/agent-selector';
import { useFeature } from '@/hooks/use-feature';
import { useConfirm } from '@/components/ui/dialogs';
import { toast } from '@/components/ui/toast';
import { useStartNewChat } from '../lib/use-start-new-chat';
import { ConversationItem } from './conversation-item';
import { ProjectGroup } from './project-group';
import { chatRosterSections } from './chat-section-agents';
import './chat-components.css';

export function ChatSection({ collapsed, detailOnly }: { collapsed: boolean; detailOnly?: boolean }) {
  const isMobile = useIsMobile();
  const isMobilePanel = isMobile && !!detailOnly;
  const iconSize = isMobilePanel ? 14 : 12;
  const listItemProps = { mobilePanel: isMobilePanel };
  const router = useRouter();
  const pathname = usePathname();
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [showAllAgents, setShowAllAgents] = useState(false);
  const [agentMenuId, setAgentMenuId] = useState<string | null>(null);
  const [showAllSkills, setShowAllSkills] = useState(false);
  const [skillMenuId, setSkillMenuId] = useState<string | null>(null);
  const { confirm, dialog: confirmDialog } = useConfirm();

  // Narrow selectors: streamed tokens rebuild `conversations` on every chunk and
  // must not re-render the sidebar unless listed metadata changes.
  const activeConversationId = useWorkspaceStore((s) => s.activeConversationId);
  const setActiveConversation = useWorkspaceStore((s) => s.setActiveConversation);
  const setMobilePendingChatSlug = useWorkspaceStore((s) => s.setMobilePendingChatSlug);
  const projects = useWorkspaceStore((s) => s.projects);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const selectedAgent = useWorkspaceStore((s) => s.selectedAgent);
  const agentExplicitlySelected = useWorkspaceStore((s) => s.agentExplicitlySelected);
  const setSelectedAgent = useWorkspaceStore((s) => s.setSelectedAgent);
  const togglePinConversation = useWorkspaceStore((s) => s.togglePinConversation);
  const toggleArchiveConversation = useWorkspaceStore((s) => s.toggleArchiveConversation);
  const renameConversation = useWorkspaceStore((s) => s.renameConversation);
  const deleteConversation = useWorkspaceStore((s) => s.deleteConversation);
  const allConversations = useWorkspaceConversationSummaries();

  const agents = useAgentsStore((s) => s.agents);
  const setDefaultAgent = useAgentsStore((s) => s.setDefaultAgent);
  const fetchAgents = useAgentsStore((s) => s.fetchAgents);
  const canManageAgents = useFeature('agents');
  const canUseSkills = useFeature('skills');
  const skillsByWorkspace = useSkillsStore((s) => s.skillsByWorkspace);
  const deleteSkill = useSkillsStore((s) => s.deleteSkill);
  const currentUserId = useAuthStore((s) => s.user?.id);
  const administration = useWorkspaceAdministration(currentWorkspaceId);
  const skillEditor = { userId: currentUserId, ...administration };
  const privateTo = usePrivateTo();
  const setPendingComposerText = useWorkspaceStore((s) => s.setPendingComposerText);
  const safeAgents = useMemo(() => (Array.isArray(agents) ? agents : []), [agents]);

  const safeProjects = useMemo(() => (Array.isArray(projects) ? projects : []), [projects]);
  const conversations = useMemo(() => allConversations.filter((c) => !c.archived), [allConversations]);
  const isChatRoute = pathname.startsWith(getWorkspacePath(currentWorkspaceId, '/chat'));
  const isNewChatState = isChatRoute && !activeConversationId;
  const isNewChatActive = isNewChatState && !agentExplicitlySelected;

  useEffect(() => {
    if (!currentWorkspaceId) return;
    void fetchAgents(currentWorkspaceId);
  }, [currentWorkspaceId, fetchAgents]);

  // Warm thread routes while the mobile list is visible so the first open feels instant.
  useEffect(() => {
    if (!isMobilePanel || !currentWorkspaceId) return;
    router.prefetch(newChatPath(currentWorkspaceId));
    for (const conv of conversations.slice(0, 15)) {
      router.prefetch(getWorkspacePath(currentWorkspaceId, `/chat/${conv.id}`));
    }
  }, [isMobilePanel, currentWorkspaceId, conversations, router]);

  const sortedAgents = useMemo(() => {
    const lastUsedAt = new Map<string, number>();
    for (const conv of allConversations) {
      if (!conv.agent) continue;
      const t = new Date(conv.updatedAt).getTime();
      if (t > (lastUsedAt.get(conv.agent) ?? 0)) lastUsedAt.set(conv.agent, t);
    }
    return [...safeAgents]
      .sort((a, b) => {
        if (a.isDefault !== b.isDefault) return a.isDefault ? -1 : 1;
        const usedDiff = (lastUsedAt.get(b.id) ?? 0) - (lastUsedAt.get(a.id) ?? 0);
        if (usedDiff !== 0) return usedDiff;
        return a.name.localeCompare(b.name);
      });
  }, [safeAgents, allConversations]);

  const { visible: visibleAgents, hiddenCount: hiddenAgentCount } = useMemo(
    () => chatRosterSections(sortedAgents, showAllAgents),
    [sortedAgents, showAllAgents]
  );

  const sortedSkills = useMemo(() => {
    const workspaceSkills = currentWorkspaceId
      ? (skillsByWorkspace[currentWorkspaceId] ?? [])
      : [];
    return workspaceSkills
      .filter((s) => s.enabled)
      .sort((a, b) => {
        const ta = a.lastUsedAt ? new Date(a.lastUsedAt).getTime() : 0;
        const tb = b.lastUsedAt ? new Date(b.lastUsedAt).getTime() : 0;
        if (ta !== tb) return tb - ta;
        return new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime();
      });
  }, [skillsByWorkspace, currentWorkspaceId]);

  const SKILLS_PREVIEW_COUNT = 3;
  const visibleSkills = showAllSkills ? sortedSkills : sortedSkills.slice(0, SKILLS_PREVIEW_COUNT);
  const hiddenSkillCount = sortedSkills.length - SKILLS_PREVIEW_COUNT;

  const handleUseSkill = useCallback(
    (slug: string) => {
      setPendingComposerText(`/${slug} `);
      setMobilePendingChatSlug(NEW_CHAT_SLUG);
      router.push(newChatPath(currentWorkspaceId));
    },
    [setPendingComposerText, setMobilePendingChatSlug, router, currentWorkspaceId]
  );

  const pinnedConvs = useMemo(() => conversations.filter((c) => c.pinned), [conversations]);
  const recentConvs = useMemo(() => conversations.filter((c) => !c.pinned && !c.projectId), [conversations]);

  const projectGroups = useMemo(() => {
    const projectConvs = conversations.filter((c) => c.projectId && !c.pinned);
    return safeProjects.map((project) => ({
      ...project,
      conversations: projectConvs.filter((c) => c.projectId === project.id),
    }));
  }, [conversations, safeProjects]);

  // Same action as the topnav File → New Chat.
  const handleNewChat = useStartNewChat();

  const handleChatHeaderNavigate = useCallback(() => {
    if (!agentExplicitlySelected) {
      const defaultAgent =
        safeAgents.find((a) => a.isDefault) ??
        safeAgents[0];
      if (defaultAgent) setSelectedAgent(defaultAgent.id);
    }
    setActiveConversation(null);
  }, [safeAgents, agentExplicitlySelected, setSelectedAgent, setActiveConversation]);

  const handleSelectConversation = useCallback((id: string) => {
    setMobilePendingChatSlug(id);
    setActiveConversation(id);
    router.push(getWorkspacePath(currentWorkspaceId, `/chat/${id}`));
  }, [setMobilePendingChatSlug, setActiveConversation, router, currentWorkspaceId]);

  // Stable row callbacks: ConversationItem is memoized, so inline closures here
  // would re-render every row whenever this section renders.
  const handleStartRename = useCallback((id: string) => setRenamingId(id), []);
  const handleCancelRename = useCallback(() => setRenamingId(null), []);
  const handleRename = useCallback(
    (id: string, newTitle: string) => {
      renameConversation(id, newTitle);
      setRenamingId(null);
    },
    [renameConversation]
  );
  const handleDelete = useCallback(
    async (id: string, title: string) => {
      if (await confirm({ title: `Delete "${title}"?` })) {
        deleteConversation(id);
      }
    },
    [deleteConversation, confirm]
  );

  useEffect(() => {
    if (!currentWorkspaceId) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'i') return;
      if (e.altKey || e.shiftKey) return;
      e.preventDefault();
      handleNewChat();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [currentWorkspaceId, handleNewChat]);

  const labelClass = (asLink = false) =>
    `chat-section-label${isMobilePanel ? ' is-mobile-panel' : ''}${asLink ? ' is-link' : ''}`;

  const listRowClass = (active = false) =>
    `chat-list-row${active ? ' is-active' : ''}${isMobilePanel ? ' is-mobile-panel' : ''}`;

  return (
    <>
      {confirmDialog}
      <CollapsibleSection
        id="chat"
        icon={<MessageSquare size={18} />}
        label="Chat"
        description="Interact with ABI-powered agents"
        href={getWorkspacePath(currentWorkspaceId, '/chat')}
        collapsed={collapsed}
        detailOnly={detailOnly}
        onNavigate={handleChatHeaderNavigate}
      >
        <SidebarNewItem
          label="New Chat"
          title="New chat (Ctrl+I)"
          onClick={handleNewChat}
          active={isNewChatActive}
          mobilePanel={isMobilePanel}
        />

        <div className="chat-section-group">
          {canManageAgents ? (
            <Link
              href={getWorkspacePath(currentWorkspaceId, '/settings/agents')}
              className={labelClass(true)}
            >
              Agents
            </Link>
          ) : (
            <p className={labelClass()}>Agents</p>
          )}
          {visibleAgents.length === 0 && (
            <p className="chat-section-hint">No agents available yet</p>
          )}
          {visibleAgents.map((agent) => {
            const isSelected = isNewChatState && agentExplicitlySelected && selectedAgent === agent.id;

            return (
              <div key={agent.id} className="chat-list-row-wrap">
                <button
                  type="button"
                  onClick={() => {
                    setSelectedAgent(agent.id, true);
                    setActiveConversation(null);
                    setMobilePendingChatSlug(NEW_CHAT_SLUG);
                    router.push(newChatPath(currentWorkspaceId));
                  }}
                  className={listRowClass(isSelected)}
                >
                  <span
                    className={`chat-list-row-avatar${!agent.logoUrl ? (isSelected ? ' is-accent' : ' is-muted') : ''}`}
                  >
                    <AgentAvatar agent={agent} size={iconSize} />
                  </span>
                  <span className="chat-list-row-title">{agent.name}</span>
                  {agent.isDefault && (
                    <span className="chat-list-row-badge">Default</span>
                  )}
                  <div
                    className="chat-list-row-menu-trigger"
                    onClick={(e) => {
                      e.stopPropagation();
                      setAgentMenuId(agentMenuId === agent.id ? null : agent.id);
                    }}
                    role="presentation"
                  >
                    <MoreVertical size={12} />
                  </div>
                </button>

                {agentMenuId === agent.id && (
                  <>
                    <div className="chat-context-menu-backdrop" onClick={() => setAgentMenuId(null)} />
                    <div className="chat-context-menu">
                      {/* The workspace default is an agent's configuration
                          (UpdateAgent): the workspace's admins'. */}
                      {administration.workspaceAdmin && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            void setDefaultAgent(agent.id);
                            setAgentMenuId(null);
                          }}
                          disabled={agent.isDefault}
                          className="chat-context-menu-item"
                        >
                          <Star size={12} />
                          {agent.isDefault ? 'Default agent' : 'Set as default'}
                        </button>
                      )}
                      {canManageAgents && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setAgentMenuId(null);
                            router.push(getWorkspacePath(currentWorkspaceId, `/settings/agents/${agent.id}`));
                          }}
                          className="chat-context-menu-item"
                        >
                          <Edit2 size={12} />
                          Edit agent
                        </button>
                      )}
                    </div>
                  </>
                )}
              </div>
            );
          })}
          {hiddenAgentCount > 0 && (
            <button
              type="button"
              onClick={() => setShowAllAgents(!showAllAgents)}
              className={`chat-section-show-more${isMobilePanel ? ' is-mobile-panel' : ''}`}
            >
              <ChevronRight
                size={iconSize}
                className={`chat-section-show-more-chevron${showAllAgents ? ' is-expanded' : ''}`}
              />
              <span>{showAllAgents ? 'Show less' : `Show ${hiddenAgentCount} more`}</span>
            </button>
          )}
        </div>

        {canUseSkills && (
          <div className="chat-section-group">
            <Link
              href={getWorkspacePath(currentWorkspaceId, '/settings/skills')}
              className={labelClass(true)}
            >
              Skills
            </Link>
            {sortedSkills.length === 0 && (
              <p className="chat-section-hint">Type /create-skill in the chat and the Skills agent adds one</p>
            )}
            {visibleSkills.map((skill) => (
              <div key={skill.id} className="chat-list-row-wrap">
                <button
                  type="button"
                  onClick={() => handleUseSkill(skill.slug)}
                  title={skill.description || skill.name}
                  className={listRowClass()}
                >
                  <Zap size={iconSize} className="chat-list-row-icon" />
                  <span className="chat-list-row-title">
                    {skill.name}
                    <span className="chat-list-row-skill-slug">/{skill.slug}</span>
                  </span>
                  <div
                    className="chat-list-row-menu-trigger"
                    onClick={(e) => {
                      e.stopPropagation();
                      setSkillMenuId(skillMenuId === skill.id ? null : skill.id);
                    }}
                    role="presentation"
                  >
                    <MoreVertical size={12} />
                  </div>
                </button>

                {skillMenuId === skill.id && (
                  <>
                    <div className="chat-context-menu-backdrop" onClick={() => setSkillMenuId(null)} />
                    <div className="chat-context-menu">
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setSkillMenuId(null);
                          router.push(getWorkspacePath(currentWorkspaceId, `/settings/skills/${skill.id}`));
                        }}
                        className="chat-context-menu-item"
                      >
                        <Edit2 size={12} />
                        Edit skill
                      </button>
                      {canDeleteSkill(skill, skillEditor) && (
                        <button
                          type="button"
                          onClick={async (e) => {
                            e.stopPropagation();
                            setSkillMenuId(null);
                            if (await confirm({ title: `Delete skill "/${skill.slug}"?` })) {
                              void deleteSkill(skill.id).catch((err) =>
                                toast.error('Failed to delete skill', err instanceof Error ? err.message : undefined)
                              );
                            }
                          }}
                          className="chat-context-menu-item is-destructive"
                        >
                          <Trash2 size={12} />
                          Delete
                        </button>
                      )}
                    </div>
                  </>
                )}
              </div>
            ))}
            {hiddenSkillCount > 0 && (
              <button
                type="button"
                onClick={() => setShowAllSkills(!showAllSkills)}
                className={`chat-section-show-more${isMobilePanel ? ' is-mobile-panel' : ''}`}
              >
                <ChevronRight
                  size={iconSize}
                  className={`chat-section-show-more-chevron${showAllSkills ? ' is-expanded' : ''}`}
                />
                <span>{showAllSkills ? 'Show less' : `Show ${hiddenSkillCount} more`}</span>
              </button>
            )}
          </div>
        )}

        {pinnedConvs.length > 0 && (
          <div className="chat-section-group">
            <p className={labelClass()}>Pinned</p>
            {pinnedConvs.map((conv) => (
              <ConversationItem
                key={conv.id}
                id={conv.id}
                title={conv.title}
                pinned
                isActive={isChatRoute && activeConversationId === conv.id}
                onClick={handleSelectConversation}
                onPin={togglePinConversation}
                onArchive={toggleArchiveConversation}
                isRenaming={renamingId === conv.id}
                onStartRename={handleStartRename}
                onRename={handleRename}
                onCancelRename={handleCancelRename}
                onDelete={handleDelete}
                {...listItemProps}
              />
            ))}
          </div>
        )}

        {projectGroups.filter((p) => p.conversations.length > 0).map((project) => (
          <ProjectGroup
            key={project.id}
            name={project.name}
            conversations={project.conversations}
            activeId={isChatRoute ? activeConversationId : null}
            onSelect={handleSelectConversation}
            onPin={togglePinConversation}
            onArchive={toggleArchiveConversation}
            renamingId={renamingId}
            onStartRename={handleStartRename}
            onRename={handleRename}
            onCancelRename={handleCancelRename}
            onDelete={handleDelete}
            {...listItemProps}
          />
        ))}

        {recentConvs.length > 0 && (
          <div className="chat-section-group">
            <p className={labelClass()}>Recent</p>
            {recentConvs.slice(0, 10).map((conv) => (
              <ConversationItem
                key={conv.id}
                id={conv.id}
                title={conv.title}
                isActive={isChatRoute && activeConversationId === conv.id}
                onClick={handleSelectConversation}
                onPin={togglePinConversation}
                onArchive={toggleArchiveConversation}
                isRenaming={renamingId === conv.id}
                onStartRename={handleStartRename}
                onRename={handleRename}
                onCancelRename={handleCancelRename}
                onDelete={handleDelete}
                {...listItemProps}
              />
            ))}
          </div>
        )}

        {privateTo ? (
          <PrivateToPerson what="Chat history" />
        ) : (
          conversations.length === 0 && <p className="chat-section-empty">No conversations yet</p>
        )}
      </CollapsibleSection>
    </>
  );
}
