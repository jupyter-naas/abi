'use client';

import { useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { ChevronRight } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { useWorkspaceStore, type SidebarSection } from '@/stores/workspace';
import { activeSuggestions, suggestionHint, type ChatSuggestion } from '@/lib/suggestion-row';
import { createPersistedOpenState } from '@/lib/persisted-open-state';
import { useScrollEdges } from '@/hooks/use-scroll-edges';

// Maps CTA paths to their corresponding SidebarSection IDs.
const CTA_SECTION_MAP: Record<string, SidebarSection> = {
  '/marketplace': 'marketplace',
  '/apps': 'apps',
};

const openState = createPersistedOpenState('nexus.chat.suggestionsOpenByAgent');

/**
 * Agent-scoped "Suggestions" container above the composer: a single
 * clickable header that expands in place to reveal the full suggestion
 * list. Can stack with `FilesBlock` / `DocumentsFilesBlock` /
 * `PresentationInfoBlock` / `DocumentInfoBlock` and sits flush
 * on the composer input box below the stack: shared border, no gap, via
 * `.chat-composer-header-block` in chat-agent-selector.css. Whichever block
 * actually renders first in the stack (order varies, and siblings can hide
 * themselves) picks up the top border/radius via the `first:` variant, so no
 * component needs to know its position.
 *
 * `compact` (phones): one row of chips to swipe, a tap sends, and no strip to
 * open first. It sits above the composer box on its own.
 */
export function SuggestionsBlock({
  agentId,
  suggestions,
  onSuggestionClick,
  onSuggestionHover,
  onSuggestionLeave,
  compact = false,
}: {
  agentId?: string | null;
  suggestions?: ChatSuggestion[];
  compact?: boolean;
  onSuggestionClick: (prompt: string) => void;
  onSuggestionHover?: (value: string) => void;
  onSuggestionLeave?: () => void;
}) {
  const t = useTranslations('chat.composerBlocks');
  const router = useRouter();
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  const [open, setOpen] = useState(() => (agentId ? openState.load(agentId) : false));
  const chips = useMemo(() => activeSuggestions(suggestions), [suggestions]);
  const { ref: chipRowRef, fadeProps } = useScrollEdges<HTMLDivElement>(compact && chips.length > 0);

  // Restore the remembered state whenever the agent underneath it changes.
  useEffect(() => {
    setOpen(agentId ? openState.load(agentId) : false);
  }, [agentId]);

  const setPanelOpen = (next: boolean) => {
    setOpen(next);
    if (agentId) openState.save(agentId, next);
  };

  const toggleOpen = () => {
    setOpen((value) => {
      const next = !value;
      if (agentId) openState.save(agentId, next);
      return next;
    });
  };

  if (chips.length === 0) return null;

  const activate = (suggestion: ChatSuggestion) => {
    onSuggestionLeave?.();
    if (suggestion.cta) {
      const sectionId = (CTA_SECTION_MAP[suggestion.cta] ??
        suggestion.cta.replace(/^\//, '')) as SidebarSection;
      setActivePanelSection(sectionId);
      router.push(suggestion.cta);
      setPanelOpen(false);
      return;
    }
    onSuggestionClick(suggestion.value);
    setPanelOpen(false);
  };

  if (compact) {
    return (
      <div ref={chipRowRef} className="chat-suggestion-chips scroll-fade scrollbar-none" aria-label={t('suggestedQuestions')} {...fadeProps}>
        {chips.map((suggestion) => (
          <button
            key={`${suggestion.label}:${suggestion.value}`}
            type="button"
            className="chat-suggestion-chip"
            onClick={() => activate(suggestion)}
          >
            <bdi>{suggestion.label}</bdi>
          </button>
        ))}
      </div>
    );
  }

  return (
    <div className="chat-composer-header-block border-x border-b border-border/50 first:rounded-t-2xl first:border-t">
      <button
        type="button"
        className="chat-composer-header-toggle"
        aria-expanded={open}
        onClick={toggleOpen}
      >
        <ChevronRight
          size={12}
          className={cn('chat-composer-header-toggle-chevron shrink-0', open && 'is-open')}
        />
        <span className="chat-composer-header-toggle-label">{t('suggestions', { count: chips.length })}</span>
      </button>
      {open && (
        <ul
          className="chat-slides-composer-list chat-composer-header-list"
          aria-label={t('suggestedQuestions')}
          onMouseLeave={() => onSuggestionLeave?.()}
        >
          {chips.map((suggestion) => {
            const hint = suggestionHint(suggestion);
            return (
              <li key={`${suggestion.label}:${suggestion.value}`}>
                <button
                  type="button"
                  className="chat-slides-composer-row"
                  onMouseEnter={() =>
                    onSuggestionHover?.(suggestion.cta ? suggestion.label : suggestion.value)
                  }
                  onClick={() => activate(suggestion)}
                >
                  <span className="chat-slides-composer-row-text">
                    <span dir="auto" className="chat-slides-composer-row-name chat-suggestion-row-name [text-align:match-parent]">{suggestion.label}</span>
                    {hint ? <span dir="auto" className="chat-slides-composer-row-hint [text-align:match-parent]">{hint}</span> : null}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
