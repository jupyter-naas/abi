import assert from "node:assert/strict";
import { afterEach, it } from "node:test";

const originals = { window: globalThis.window, document: globalThis.document };
afterEach(() => {
  for (const [name, value] of Object.entries(originals)) {
    if (value === undefined) delete globalThis[name];
    else globalThis[name] = value;
  }
});

/** The page as Nexus opens it: sandboxed, its grant in its path, its workspace in its query. */
function page(pathname, search = "", parent = null) {
  const self = { location: { pathname, search } };
  self.parent = parent || self;
  globalThis.window = self;
  globalThis.document = { referrer: "" };
}

let loads = 0;
async function nexus() {
  loads += 1;
  return import(`./nexus.js?nexus-test=${loads}`);
}

it("sends the grant of its URL to the app's API and reads its workspace from the URL", async () => {
  page("/app-module/abi_gk_abc_def/acme/people/people/web/index.html", "?workspace=ws-1");
  const { isBundledInNexus, nexusAuthHeaders, nexusWorkspaceId } = await nexus();

  assert.equal(isBundledInNexus(), true);
  assert.deepEqual(nexusAuthHeaders(), { Authorization: "Bearer abi_gk_abc_def" });
  assert.equal(nexusWorkspaceId(), "ws-1");
});

it("never reads the window that frames it", async () => {
  // A sandboxed page cannot: reading it throws. Nothing here may try.
  const parent = {
    get location() {
      throw new Error("SecurityError: the parent was read");
    },
    get localStorage() {
      throw new Error("SecurityError: the parent's storage was read");
    },
  };
  page("/app-module/abi_gk_abc_def/acme/people/people/web/index.html", "", parent);
  const { nexusAuthHeaders, nexusWorkspaceId } = await nexus();

  assert.equal(nexusWorkspaceId(), null);
  assert.deepEqual(nexusAuthHeaders(), { Authorization: "Bearer abi_gk_abc_def" });
});

it("standalone, it sends no credential", async () => {
  page("/people/index.html", "?workspace=ws-1");
  const { isBundledInNexus, nexusAuthHeaders } = await nexus();

  assert.equal(isBundledInNexus(), false);
  assert.deepEqual(nexusAuthHeaders(), {});
});
