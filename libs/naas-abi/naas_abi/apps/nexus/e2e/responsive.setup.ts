import { test as setup } from '@playwright/test';
import { signIn } from './sign-in';

/**
 * Signs in once for the responsive spec and saves the session where its projects read it
 * (`storageState` in playwright.responsive.config.ts). A saved session given in
 * `NEXUS_E2E_STORAGE_STATE` is used as it is.
 */
setup('sign in', async ({ page }, testInfo) => {
  setup.skip(!!process.env.NEXUS_E2E_STORAGE_STATE, 'NEXUS_E2E_STORAGE_STATE names a saved session');
  setup.setTimeout(180_000);
  await signIn(page);
  await page.context().storageState({ path: testInfo.project.metadata.authState as string });
});
