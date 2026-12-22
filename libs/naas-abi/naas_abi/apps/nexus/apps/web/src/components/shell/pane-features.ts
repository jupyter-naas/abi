import { Globe, MessageSquare } from 'lucide-react';

export const PANE_FEATURES = {
  chat: { id: 'chat', label: 'Side chat', icon: MessageSquare },
  browser: { id: 'browser', label: 'Browser', icon: Globe },
} as const;

export function openBrowserTab(bridge: AbiDesktopBridge) {
  return bridge.browserCommand('new').then(() =>
    bridge.browserCommand('navigate', 'https://www.google.com/'),
  );
}
