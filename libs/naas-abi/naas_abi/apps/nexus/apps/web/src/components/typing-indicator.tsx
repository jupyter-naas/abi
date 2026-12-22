/**
 * Typing indicator component
 * Shows who's currently typing in a conversation
 */

'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { useWebSocket } from '@/contexts/websocket-context';
import { useEffect, useState } from 'react';

interface TypingIndicatorProps {
  conversationId: string;
  users?: Array<{ id: string; name: string }>;
}

export function TypingIndicator({ conversationId, users = [] }: TypingIndicatorProps) {
  const t = useTranslations('chat.typing');
  const format = useFormatter();
  const { typingUsers } = useWebSocket();
  const [typingUserIds, setTypingUserIds] = useState<string[]>([]);

  useEffect(() => {
    const ids = typingUsers.get(conversationId) || [];
    setTypingUserIds(ids);
  }, [conversationId, typingUsers]);

  if (typingUserIds.length === 0) {
    return null;
  }

  const typingNames = typingUserIds
    .map(id => users.find(u => u.id === id)?.name || t('someone'))
    .slice(0, 3);

  const text = t('typing', { count: typingNames.length, names: format.list(typingNames) });

  return (
    <div className="flex items-center gap-2 px-4 py-2 text-xs text-muted-foreground animate-pulse">
      <div className="flex gap-1">
        <span className="inline-block w-1.5 h-1.5 bg-current rounded-full animate-bounce [animation-delay:-0.3s]" />
        <span className="inline-block w-1.5 h-1.5 bg-current rounded-full animate-bounce [animation-delay:-0.15s]" />
        <span className="inline-block w-1.5 h-1.5 bg-current rounded-full animate-bounce" />
      </div>
      <span>{text}</span>
    </div>
  );
}
