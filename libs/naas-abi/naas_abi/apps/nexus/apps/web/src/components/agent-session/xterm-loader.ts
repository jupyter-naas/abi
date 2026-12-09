/**
 * xterm.js and its fit addon, loaded in the browser only (a dynamic import: the server
 * render and the first bundle do not hold them).
 */
export interface TerminalLike {
  cols: number;
  rows: number;
  options: { disableStdin?: boolean };
  open(parent: HTMLElement): void;
  write(data: Uint8Array | string): void;
  reset(): void;
  focus(): void;
  loadAddon(addon: unknown): void;
  onData(listener: (data: string) => void): { dispose(): void };
  onBinary(listener: (data: string) => void): { dispose(): void };
  onResize(listener: (size: { cols: number; rows: number }) => void): { dispose(): void };
  dispose(): void;
}

export interface FitLike {
  fit(): void;
}

export interface Xterm {
  createTerminal(): TerminalLike;
  createFit(): FitLike;
}

export async function loadXterm(): Promise<Xterm> {
  const [{ Terminal }, { FitAddon }] = await Promise.all([import('@xterm/xterm'), import('@xterm/addon-fit')]);
  return {
    createTerminal: () =>
      new Terminal({
        cursorBlink: true,
        fontSize: 13,
        fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
        scrollback: 5000,
        allowProposedApi: false,
      }) as unknown as TerminalLike,
    createFit: () => new FitAddon(),
  };
}
