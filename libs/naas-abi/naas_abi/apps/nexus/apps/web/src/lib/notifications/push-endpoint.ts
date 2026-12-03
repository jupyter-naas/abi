/**
 * The push endpoint of this browser's subscription, remembered when push is turned on
 * or read (`push.ts`). The sign-out reads it at once, with no wait, and names it in the
 * logout request: the server then forgets that device of the person signing out in the
 * same request (`stores/auth.ts`). No imports: the auth store loads it directly.
 */
const KEY = 'nexus-push-endpoint';

export function rememberPushEndpoint(endpoint: string | null): void {
  try {
    if (endpoint) window.localStorage.setItem(KEY, endpoint);
    else window.localStorage.removeItem(KEY);
  } catch {
    // No storage (private mode, blocked): the push service's 404/410 removes the device later.
  }
}

export function rememberedPushEndpoint(): string | null {
  try {
    return window.localStorage.getItem(KEY) || null;
  } catch {
    return null;
  }
}
