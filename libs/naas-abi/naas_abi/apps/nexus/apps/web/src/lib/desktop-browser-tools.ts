import { authFetch } from '@/stores/auth';

type BrowserRequest = { tool: 'browser_open'; url: string } | { tool: 'browser_read_active' };

type BrowserTurn = { message: string; workspace_id: string; conversation_id?: string; agent: string };

async function browserDecision(
  apiBase: string,
  request: BrowserTurn & {
    active_page_url?: string;
    active_page_title?: string;
    research_page?: { text: string; links: NonNullable<AbiBrowserPage['links']> };
  },
) {
  const response = await authFetch(`${apiBase}/api/chat/desktop-browser/tool`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request),
    signal: AbortSignal.timeout(15_000),
  });
  return response.ok ? response.json() : {};
}

export async function chooseBrowserTool(
  bridge: AbiDesktopBridge,
  apiBase: string,
  request: BrowserTurn,
): Promise<BrowserRequest | undefined> {
  const state = await bridge.browserCommand('state');
  const active = state?.tabs.find((tab) => tab.id === state.activeTab);
  const decision = await browserDecision(apiBase, {
    ...request,
    active_page_url: active?.url && active.url.length <= 2048 ? active.url : undefined,
    active_page_title: active?.title.slice(0, 300),
  });
  if (decision.tool === 'browser_read_active') return { tool: 'browser_read_active' };
  if (decision.tool === 'browser_open' && typeof decision.url === 'string') {
    const url = new URL(decision.url);
    if (url.protocol === 'https:' && !url.username && !url.password) {
      return { tool: 'browser_open', url: url.href };
    }
  }
}

export async function browser_open(bridge: AbiDesktopBridge, url: string) {
  await bridge.browserCommand('new');
  await bridge.browserCommand('navigate', url);
}

export async function browser_read_active(bridge: AbiDesktopBridge) {
  return bridge.readActiveTab();
}


export async function researchActiveSite(
  bridge: AbiDesktopBridge,
  apiBase: string,
  request: BrowserTurn,
) {
  const pages = [await browser_read_active(bridge)];
  const visited = new Set([pages[0].url]);
  const origin = new URL(pages[0].url).origin;

  for (let hop = 0; hop < 3; hop++) {
    const current = pages[pages.length - 1];
    if (current.tabId === undefined) break;
    const links = (current.links ?? []).filter(({ url }) =>
      url.startsWith(`${origin}/`) && url.startsWith('https:') && !visited.has(url),
    );
    if (!links.length) break;

    try {
      const decision = await browserDecision(apiBase, {
        ...request,
        active_page_url: current.url,
        active_page_title: current.title,
        research_page: { text: current.text.slice(0, 3500), links },
      });
      if (decision.tool !== 'browser_follow_link' || !Number.isInteger(decision.link_index)) break;
      const link = links[decision.link_index];
      if (!link) break;

      await bridge.browserCommand('follow-link', {
        tabId: current.tabId,
        fromUrl: current.url,
        url: link.url,
      });
      const next = await browser_read_active(bridge);
      if (next.tabId !== current.tabId || new URL(next.url).origin !== origin || visited.has(next.url)) break;
      visited.add(link.url);
      visited.add(next.url);
      pages.push(next);
    } catch {
      break;
    }
  }

  return pages;
}
