'use client';

import { Bot, User, Cpu, Brain, Sparkles, Zap, Target, Search } from 'lucide-react';
import { useEffect, useState } from 'react';
import type { Agent } from '@/stores/agents';
import { getLogoUrl } from '@/lib/logo-url';

const iconComponents = {
  user: User,
  bot: Bot,
  cpu: Cpu,
  brain: Brain,
  sparkles: Sparkles,
  zap: Zap,
  target: Target,
  search: Search,
};

function AgentIcon({ icon, size = 16 }: { icon: Agent['icon']; size?: number }) {
  const IconComponent = iconComponents[icon] || Sparkles;
  return <IconComponent size={size} />;
}

export function AgentAvatar({ agent, size = 16 }: { agent: Agent; size?: number }) {
  const src = getLogoUrl(agent.logoUrl);
  const [imgReady, setImgReady] = useState(false);

  useEffect(() => {
    setImgReady(false);
  }, [src]);

  return (
    <>
      {(!src || !imgReady) && <AgentIcon icon={agent.icon} size={size} />}
      {src ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img
          src={src}
          alt={agent.name}
          className={imgReady ? 'h-full w-full object-cover' : 'hidden'}
          onLoad={() => setImgReady(true)}
          onError={() => setImgReady(false)}
        />
      ) : null}
    </>
  );
}
