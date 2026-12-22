export {};

declare global {
  interface AbiBrowserState {
    activeTab?: number;
    tabs: Array<{ id: number; title: string; url: string }>;
  }

  interface AbiBrowserPage {
    tabId?: number;
    url: string;
    title: string;
    text: string;
    truncated: boolean;
    links?: Array<{ label: string; url: string }>;
  }

  interface AbiDesktopBridge {
    browserCommand(
      command: string,
      value?: string | number | { x: number; y: number; width: number; height: number } | { tabId: number; fromUrl: string; url: string } | null,
    ): Promise<AbiBrowserState | undefined>;
    onBrowserState(callback: (state: AbiBrowserState) => void): () => void;
    readActiveTab(): Promise<AbiBrowserPage>;
  }

  interface Window {
    abiDesktop?: AbiDesktopBridge & { mainBrowser?: AbiDesktopBridge; compactTitleBar?: boolean };
  }
}
