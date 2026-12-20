# ABI Desktop

Run the existing Nexus API and web app first. From the Nexus directory, use Node.js 22.12 or newer and run:

```sh
pnpm install --frozen-lockfile
pnpm --filter abi-desktop exec install-electron --no
pnpm --filter abi-desktop start
```

Electron opens Nexus at `http://localhost:3000`. Set `ABI_DESKTOP_NEXUS_URL` to use another Nexus origin.

After signing in, open the top-right side panel and choose **Browser**. Load a page alongside the main chat. Then select **Joindre l’onglet actif** in the Nexus chat. The title, URL, and up to 12,000 characters of visible page text are added to the draft for review. Send the message normally. Switching browser tabs changes the page used by the next attachment.

You can also ask Abi to answer a question about the page already open. On Desktop 0.0.3 or later, Abi can choose up to three links on the same HTTPS site, follow them in the visible tab, and cite the pages it read. This requires a compatible ABI endpoint and a model that supports tool calls.

The browser uses a separate Chromium session. Site popups and permission requests are disabled in this MVP. The Read Tab bridge is available to the configured Nexus origin in the main frame.

## Connect to another ABI instance

Choose **ABI Desktop → Instance ABI…** (⌘,) and enter the instance's Nexus web URL. The app saves the address and keeps login sessions separate by origin. Remote instances use HTTPS. Nexus handles API routing using that deployment's configuration. The chat attachment button requires a Nexus build that includes the desktop bridge.

## Build a local Apple Silicon disk image

With Electron installed as above, run from the Nexus directory:

```sh
ABI_DESKTOP_NEXUS_URL=http://localhost:12717 bash apps/desktop/scripts/package-mac.sh /tmp/ABI-Desktop-arm64.dmg
```

The sample address points to a separately running Nexus instance. Use the URL printed by your ABI deployment. The app is ad hoc signed for local testing.
