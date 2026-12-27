# Nexus in several languages (#2138)

Every label, message and piece of text the web app writes comes from one catalog per language.
English (`messages/en.json`) is the source; French (`messages/fr.json`) is its translation, kept whole
by every pull request. Nine more languages may lag behind them (es, de, nl, zh, ru, ja, ko, hi, ar;
"Languages that may lag", below). The rule
is kept by a test (the guard, below) that every pull request runs. Decisions: ADR
`docs/adr/20261221_nexus_i18n.md` (D1 to D8; D4 amended on 2026-12-22, #2186).

A platform administrator changes any text, and adds a language, in Platform settings › Language
(#2193): what they save goes over these files at each render ("Texts changed by an administrator",
below).

## Building a feature: the checklist

Any page, component, store or `lib` file that shows text to a person, in the same pull request:

1. **No literal text in the code.** Each label, message, `aria-label`, `title`, `placeholder`, toast
   and error a person reads is a key of your feature's namespace in `messages/en.json` **and**
   `messages/fr.json` (French from the glossary below, vouvoiement), read with `t('key')`.
2. **Your namespace reaches your routes:** an `IntlScope` in the route's server layout (recipe, step 1).
3. **Sentences, plurals, dates and numbers** are one ICU message and the formatter, never pieces glued
   in code or `toLocaleString` (steps 6 to 8).
4. **Code outside components** returns `msg(key, values)` or throws `UserError`; the component shows
   it with `useText()` (step 9). The API's own messages are shown as received.
5. **Shared words** come from `common` (Save, Cancel, Delete…); a new one stays in your namespace.
6. **Check:** `pnpm test` (the guard and the catalog parity fail on a literal or a missing French key),
   `pnpm typecheck` (a missing English key), and the page in French and in the pseudo-language
   (How to, below).

## How it works

- **Library:** next-intl (D1), without the language in the URL (D3): URLs, redirects and
  `/org/<slug>/…` are the same in every language. `next.config.js` names `src/i18n/request.ts`.
- **Languages:** one list, `apps/nexus/languages.json` (code and own name), read by `config.ts`
  (`CATALOG_LANGUAGES`) and by the API (`apps/api/app/core/languages.py`, `SUPPORTED_LANGUAGES`). It sits at
  the root of the Nexus app because both sides reach it there: the `naas-abi` wheel packages it
  (package data) and the web images copy it next to `apps/web` (`COPY languages.json`).
  `config.test.ts` and `languages_test.py` prove both read the file. An administrator may add others:
  a component reads the whole list with `useLanguages()` (`languages.tsx`), never `CATALOG_LANGUAGES`.
- **Where a page's language comes from (D4, as changed by #2186)**, decided by one pure function,
  `resolve.ts` (`resolveLocale`), from three levels, each of which is chosen or left unset:
  1. **the person** (Account › Appearance): Not set (the default), English or Français. When set, it
     wins. The account's `language` is mirrored in the `nexus-language` cookie so the server renders the
     first paint in it;
  2. **the workspace** (Workspace settings › General › Language): Not set (the default), English or
     Français. It applies to the people who set none (`workspaces.language`);
  3. **the organization** (Organization settings › General › Language): English or Français, never
     empty (English by default; the API reads an unset one as `en` and refuses to clear it,
     `organizations.default_language`).

  There is **no platform default** (`tenant.default_language` is gone) and **no browser language**, with one exception: the sign-in
  page without an organization (`/auth/login`) follows the browser (`Accept-Language`), else English.
  `/org/<slug>/auth/login` follows that organization. Nobody is identified on a sign-in page, so a
  person's cookie does not apply there.

  *Which workspace or organization?* The server asks where the page is (`request-scope.ts`, from the path
  the middleware hands over in the `x-nexus-pathname` header): a workspace page (`/workspace/<id>/…`,
  `/org/<slug>/workspace/<id>/…`) follows its workspace; an organization's settings pages
  (`/organizations/<id>/…`) follow that organization; everywhere else (Account, Platform settings, no
  workspace) the **last workspace opened** (the `nexus-last-workspace` cookie) applies, else English.
- **Reading a workspace's or organization's language on the server (`scope-language.ts`).** The Next
  server cannot call the API with the person's session (Nexus `AGENTS.md`, "Server routes that fetch for
  a page"), so it reads two small public routes that answer `{ "language": "fr" }` and nothing else:
  `GET /api/workspaces/<id or slug>/language` (its own, else its organization's, else `en`) and
  `GET /api/organizations/<id or slug>/language` (tries the id, then the slug). An unknown one reads as
  `en`, so they reveal no workspace or organization. Each answer is cached for a minute
  (`fetchPublicJson` in `lib/internal-api.ts`: `next: { revalidate: 60 }`, 2 s timeout, 10 s failure
  backoff, shared with `lib/tenant-branding.ts`); when the API fails the page falls back to the next
  level, then to English.
- **A change reloads the page.** Saving the language at any of the three levels (the Language card, the
  workspace's field, the organization's field) waits for the API's OK, then reloads the platform
  (`reload.ts`, `reloadInNewLanguage({ scopeChanged })`: `window.location.reload()`), so every label,
  title and format is in the new language. Others see a change at their next page load, once the
  one-minute cache of the server has run out.
- **Why the reload shows the new language at once: the save stamp.** When a workspace's or an
  organization's language changed (`scopeChanged`; not for the person's own language, which is a cookie
  and never cached), the saving browser writes the time in the `nexus-language-saved` cookie
  (`markLanguageSaved`) before reloading. It lives two minutes (`LANGUAGE_SAVED_MAX_AGE`, two revalidate
  windows), so nobody keeps a private cache key for long. The server puts it in the URL of the two
  routes (`/language?v=<time>`): a new time is a new cache key, read from the API, and an older entry is
  never served for it. A cookie that only said "bypass the cache" would leave the old entry to be served
  once, after it expires, by Next's stale-while-revalidate; and `revalidateTag` would need a route to
  call and reaches one server only.
- **First paint:** the server renders `<html lang>`, the metadata and every component in that language.
  `locale-sync.tsx` (in the root layout) has one job left: it mirrors the account's language in the
  cookie (a person who signs in on a new device, or who changed it on another), and renders the page
  again (`router.refresh()`) when that changed the cookie.
- **Catalog per page:** the root layout sends the browser `common`, `ui` and `shell`
  (`ROOT_NAMESPACES` in `messages.ts`); a feature adds its own namespaces in its server layout with
  `IntlScope` (`scope.tsx`). The browser never receives the whole catalog. The messages travel in the
  page's server payload, not in its JavaScript.
- **Keys are typed** from `en.json` (`next-intl.d.ts`): a key that is not in the catalog fails
  `pnpm typecheck`.
- **Formatting:** dates, times, relative times, numbers, sizes and durations in the page's language,
  with next-intl's formatter and `format.ts`.
- **Tests:** `catalog.test.ts` (parity and ICU), `guard/guard.test.ts` (the guard), `resolve.test.ts`
  (every case of the rule), `request-scope.test.ts`, `request.test.ts`, `scope-language.test.ts`,
  `format.test.ts`, `pseudo.test.ts`, `message.test.ts`, `locale-sync.test.ts` (and `reload`),
  `app/account/appearance/language-card.test.ts`, the Language fields of Workspace and Organization
  settings › General, `proxy.test.ts`. All run in `pnpm test`.

| File | What it holds |
|---|---|
| `config.ts` | The languages, the default, the pseudo-language, the cookie names |
| `resolve.ts` | `resolveLocale` (D4) and `negotiateLocale` (`Accept-Language`) |
| `request-scope.ts` | `languageScope`: what a path asks the language of (workspace, organization, sign-in, elsewhere) |
| `scope-language.ts` | The server's read of a workspace's or organization's language (public routes, cache, save stamp) |
| `request.ts` | next-intl's request config: the request's language and catalog |
| `messages.ts` | Loading a catalog with its edited texts, `ROOT_NAMESPACES`, `pickMessages` |
| `platform-languages.ts`, `overlay.ts` | What an administrator changed: the server's read of it, and laying texts over a catalog |
| `languages.tsx` | `useLanguages`: the languages to choose from, added ones included |
| `compare.ts`, `compare-cases.json` | What a translation keeps of its English message, and the cases shared with the API |
| `client-provider.tsx`, `scope.tsx` | The root provider and `IntlScope` (a feature's namespaces) |
| `message.ts`, `registry.ts` | Messages built outside components: `msg`, `UserError`, `useText`, `translate` |
| `format.ts` | Formatting helpers |
| `locale-cookies.ts`, `locale-sync.tsx`, `reload.ts` | The language cookies, the account mirror, the reload after a save |
| `pseudo.ts` | The pseudo-languages (`en-XA`, and `ar-XB` mirrored) |
| `direction.ts`, `bidi.ts` | The direction of a language, and right to left in code |
| `direction-guard/audit.ts`, `direction-guard/guard.test.ts`, `direction-guard/allowlist.json` | The right-to-left guard |
| `guard/audit.ts`, `guard/guard.test.ts`, `guard-allowlist.json` | The guard |
| `testing.tsx` | Rendering with a catalog in tests |

## Languages that may lag (#2220 to #2227, #2250)

Spanish, German, Dutch, Simplified Chinese, Russian, Japanese, Korean, Hindi and Arabic have a catalog
each. **A pull request writes English and French, and never touches the other nine.** Nothing fails, and
no command is to be run, whatever it does to a label:

| The pull request | The nine languages, meanwhile |
|---|---|
| adds a label | show the English |
| changes its variables, tags or forms | leave their old text aside, show the English |
| rewords it, same variables | keep their present text until the next pass |
| deletes it | ignore theirs |

`completeMessages` does it when the server loads a language. What shows the English is "Not
translated" in the language's column of Platform settings › Language, where an administrator may
write it at once.

**The pass** brings the nine up to date, apart from the features (before a release, for instance):
`pnpm i18n:todo` counts what each language has to write, reworded messages included;
`pnpm i18n:todo de` lists it with the English, the French and the present text; `pnpm i18n:apply de`
writes the translations back and refuses one that does not fit (`compare.ts`; in Arabic, also a plural
without its six forms or a range not isolated left to right, `translation-checks.ts`); `pnpm i18n:done` closes the pass
(`scripts/i18n-translate.ts`). The words come from `glossary.md`.

The first version was written by an AI model, one per language, and read by no native speaker. Tone:
formal address in Spanish (usted), German (Sie), Dutch (u), Russian (вы) and Hindi (आप); polite forms
in Japanese (です・ます) and Korean (합니다); neutral in Chinese. Arabic (#2250, Modern Standard Arabic)
is neutral and formal, without needless gendered forms (verbal nouns on buttons, `يُرجى` in sentences;
`glossary.md`, "Arabic"); it was written the same way, and is to be read by a person who reads Arabic
before the right-to-left epic (#2241) goes into `main`.

## Texts changed by an administrator (#2193)

Platform settings › Language (`app/settings/language/`, `nexus:UpdatePlatformLanguages`) lists every
key with its section and its text in each language. **The files stay the source**: the database keeps
only what was changed or added, and the server lays it over the files. ADR
`docs/adr/20261222_nexus_platform_language.md`.

- **What is stored** (migration 0088): `ui_texts`, one row per language and key edited (English
  included), and `ui_languages`, the languages added (code, own name). Clearing a text in the page
  deletes its row: the file's text is back.
- **How a page gets it.** `request.ts` reads the list of languages (`platform-languages.ts`, the
  public `GET /api/languages`, one-minute cache). Each language carries a `revision`, which changes
  with every save of its texts. `messages.ts` reads the texts of a language
  (`GET /api/languages/<code>/texts`) only for a revision it has not merged yet, lays them over the
  file (`overlay.ts`) and keeps the result in memory: a platform that changed nothing pays one small
  cached read. When the API fails, pages show what was last merged, else the files.
- **A save shows at once** in the browser that made it: it writes the `nexus-language-saved` stamp and
  reloads, as a workspace's language does. Others see it within a minute, at their next page.
- **An added language** has no file: it starts from the English texts (edits included), so a key not
  translated yet shows the English. It is active at once in the three Language fields, and the API
  accepts it for a person, a workspace and an organization (`require_language`). Its code is one CLDR
  knows; dates, numbers and plurals follow it. Its column's menu renames it or deletes it, its
  translations with it: whoever chose it follows the next level (their stored code is one Nexus no
  longer has, and counts again if the language comes back). A language with a file is the code's.
- **What a text must keep** (`compare.ts`): the variables with their types, the tags, the select
  options and the plural forms the language has. The page says what is wrong and the API refuses it
  (`apps/api/app/services/languages/icu.py`, the same rules in Python; both run
  `compare-cases.json`: **change a rule on both sides, with a case**). A keyboard's apostrophe before a
  `{` would hide the variable in ICU: the page saves it as `’` (`tidyText`).
- **An upgrade** brings its new keys and keeps every edit. An edit whose key is gone, or whose English
  message now has other variables, is not shown (the file's text is); the page says why under the text.
- **A new namespace** needs its name in `settings.platform.language.sections` (a test says so).
- **Keep an edit in the code:** copy it into `messages/<code>.json` in a pull request, then clear it in
  the page once that version is deployed.
  For an added language: make its file from `GET /api/languages/<code>/texts` over `en.json`, add
  its line to `languages.json`; the edits still go over it.

## Namespaces

One top-level namespace per area of the app; keys inside name the place (`account.appearance.title`),
never the English wording, so rewording English changes no key. An area adds keys only inside its own
namespaces.

| Namespace | Paths (under `src/`) | Sub-issue |
|---|---|---|
| `common` | Shared vocabulary, frozen (below) | S1 |
| `ui` | `components/ui` (the design kit), `components/theme-toggle.tsx`, `app/global-error.tsx` | S1 |
| `shell` | `components/shell`, `components/view-as`, `app/layout.tsx` (metadata), `app/no-workspace`, `app/org/[orgSlug]/workspace`, `app/workspace/layout.tsx`, `lib/quick-open.ts`, `lib/search-providers.ts`, `lib/ontology-bfo-groups.ts`, `lib/orchestrations-sidebar.ts`, `lib/workspace-activity.ts`, `stores/workspace.ts`, `stores/files.ts` (`shell.files`); the account pages' names (`shell.accountNav`, shown by every settings page) | S1 |
| `auth` | `app/auth`, `app/org/[orgSlug]/auth` | S1 |
| `account` | `app/account`, `lib/api-keys.ts` | S1 |
| `chat` | `components/chat`, `app/workspace/[workspaceId]/chat` | S2 |
| `home` | `app/workspace/[workspaceId]/home`, `components/home` | S2 |
| `search` | `app/workspace/[workspaceId]/search`, `components/search` | S2 |
| `files` | `app/workspace/[workspaceId]/files`, `components/files` | S2 |
| `documents`, `sheets`, `slides` | `app/workspace/[workspaceId]/{documents,sheets,slides}`, `components/{documents,sheets,slides,database-view}` | S2 |
| `work` | `app/workspace/[workspaceId]/work`, `components/work`, `lib/work` | Work platform |
| `agentSessions` | `app/workspace/[workspaceId]/agent-sessions`, `components/agent-session`, `lib/agent-sessions` | Work platform |
| `apps`, `marketplace` | `app/workspace/[workspaceId]/{apps,marketplace}`, `components/apps*` | S2 |
| `orchestrations` | `app/workspace/[workspaceId]/orchestrations` | S2 |
| `verticals`, `help` | `app/workspace/[workspaceId]/{verticals,help}` | S2 |
| `graph` | `app/workspace/[workspaceId]/graph`, `components/graph` | S3 |
| `ontology` | `app/workspace/[workspaceId]/ontology`, `components/ontology` | S3 |
| `maps` | `app/workspace/[workspaceId]/maps` | S4 |
| `datasets` | `app/workspace/[workspaceId]/datasets` | S4 |
| `vectors` | `app/workspace/[workspaceId]/vectors` | S4 |
| `code` | `app/workspace/[workspaceId]/code` | S4 |
| `settings` (`settings.workspace`, `settings.organization`, `settings.platform`) | `app/workspace/[workspaceId]/settings`, `app/organizations`, `app/settings` (but System), `components/settings` | S5, S6 |
| `access`, `people`, `invitations` | `components/access`, `components/people`, the invitation pages | S5 |
| `admin` | `app/settings/system` (System) | S6 |
| `activity`, `analytics`, `requests` | `components/{activity,analytics,requests}` and their pages | S6 |

The messages built in `stores/` and `lib/` move with the feature that owns them, into its namespace.
S1 added the organization's Language field to Organization settings › General
(`settings.organization.general.language`) and gave `app/organizations` the `settings` namespace
(`app/organizations/layout.tsx`). S8 (#2186) added the workspace's
(`settings.workspace.general.language`), both built on `components/settings/language-field-card.tsx`.

### `common` (frozen)

Loading…, Name, Description, Delete, Deleting…, Refresh, Reload, Retry, Try again, Close, Cancel, Save,
Saving…, Saved, Edit, Create, Creating…, Add, Remove, Search, Copy, Copied, Back, Next, Previous, Done,
Open, Settings, Error, Something went wrong, No results, Yes, No, Confirm, Apply, Reset, Upload,
Download, Import, Export, Rename, More, More actions, Show more, Show less, Load more, Select,
Select all, Clear, Filter, Sort, Status, Type, Created, Updated, Owner, Actions, Details, Preview, View,
Show, Hide, Expand, Collapse, Dismiss, Continue, Submit, Update, New, Untitled, Other, None, All,
Unknown, Optional, Required, Enabled, Disabled, Active, Inactive, Email, Role, Members, User, Users,
Workspace, Workspaces, Organization, Account, Profile, Help, Sign in, Sign out, Date, Size, Today,
Yesterday, and `items` (`{count, plural, one {# item} other {# items}}`).

**`common` is frozen after S1:** S2 to S6 run in parallel, and two pull requests adding to it would
collide. A word an area needs that is not there goes into the area's own namespace, and the pull
request lists it; S7 moves the words several areas share into `common`.

## Recipe

How to write each kind of text with the catalog, for a new feature or a file that still has a literal
(this recipe also served the migration of every area, S2 to S6):

1. **Your namespaces.** Give the routes of your area their namespaces once, in a server layout:
   ```tsx
   // app/workspace/[workspaceId]/chat/layout.tsx (a server component; create it if the route has none)
   import { IntlScope } from '@/i18n/scope';
   export default function Layout({ children }: { children: React.ReactNode }) {
     return <IntlScope namespaces={['chat']}>{children}</IntlScope>;
   }
   ```
   A layout that is a client component (`'use client'`) moves into a file of its own
   (`chat-layout.tsx`), and `layout.tsx` becomes the server wrapper (as `app/account/layout.tsx`). A
   component of yours that the shell renders on every page (the Abi pane renders the chat) needs its
   namespace where the shell is: `app/workspace/[workspaceId]/layout.tsx`.
2. **Client component:** `const t = useTranslations('chat.thread')`, then `t('emptyTitle')`. Shared
   words: `const tc = useTranslations('common')`, `tc('save')`.
3. **Server component:** `const t = await getTranslations('chat.thread')` (from `next-intl/server`)
   in an async component; a sync one can call `useTranslations`. Metadata: `generateMetadata` with
   `getTranslations` (as `app/org/[orgSlug]/auth/login/layout.tsx`).
4. **Attributes:** `aria-label={t('close')}`, `title`, `placeholder`, `alt`: the same.
5. **Config arrays of labels** (navigation, columns, options, menus): keep a stable `id` and drop the
   English `label`; translate at render with a typed key, `t(\`columns.${column.id}\`)` (the id typed
   as a union, so a missing key fails typecheck), or store a `labelKey`. A pure helper returns ids, or
   takes a `label(id)` function from its caller (as `accountSettingsNav` in `app/account/lib/nav.ts`).
6. **Conditional texts:** `busy ? t('saving') : t('save')`; a choice among several is a `select`:
   `"{state, select, running {Running} failed {Failed} other {Pending}}"`.
7. **Built sentences and plurals:** one message with its variables, never pieces glued in code:
   `t('summary', { count, name })` with `"{count, plural, one {# file} other {# files}} in {name}"`.
   French has its own plural forms (`one` covers 0 and 1; `many` exists): write `other` always. Links
   and emphasis are tags: `t.rich('terms', { link: (chunks) => <Link href="/terms">{chunks}</Link> })`
   with `"Read the <link>terms</link>"`. A list of names: `format.list(names)`.
8. **Dates and numbers:** never `toLocaleString('en-US')` or the browser's locale. In a component,
   `const format = useFormatter()`: `format.dateTime(date, { dateStyle: 'medium' })`,
   `format.number(n)`, `format.relativeTime(date)`, `format.list(items)`; helpers in `format.ts`:
   `relativeTime`, `shortDate`, `mediumDate`, `dateTime`, `fileSize`, `duration`, `parseDate` (the API's
   naive timestamps are UTC). Code outside components takes a `Formatter` argument, or calls
   `formatter()`.
9. **Messages built outside components** (stores, `lib`, a toast raised by a store, an `Error` the
   person reads): return or throw a **key and its values**, and translate where it is shown.
   ```ts
   // stores/files.ts
   import { msg, UserError } from '@/i18n/message';
   toast.error(msg('files.upload.failed', { name }));            // the toast stack translates it
   throw new UserError(msg('files.folder.exists', { name }));     // the page shows error.text
   return { ok: false, error: msg('files.scope.invalid') };       // a result the page shows
   ```
   ```tsx
   // the component
   const text = useText();
   <Notice tone="error">{text(errorText(error, msg('files.load.failed')))}</Notice>
   ```
   A `Text` is a `Message` or a plain string: what the API says (`detail`) is shown as received (D6),
   so a field that holds either is typed `Text` and shown with `text(...)`. `errorText(error,
   fallback)` gives a `UserError`'s message, else your fallback: an `Error` thrown by the browser or a
   library speaks English. `translate(message)` translates outside React (for a browser API that wants
   a string); it reads every namespace the page received.
10. **Not translated (D6):** the API's messages, the names and descriptions given by modules, agents,
    ontologies and people, the agents' answers, technical identifiers (IRIs, SPARQL, JSON, code, IAM
    action names), brand names. A string the guard counts that is not language goes on the allowlist
    (below), with its reason.
11. **French:** in the same pull request, `fr.json` gets every key you add, from the glossary below. Same variables, plural options and tags (the parity test checks
    them). Typographic apostrophe `’` (an ASCII `'` starts an ICU quote); a no-break space before
    `: ; ? !` and inside `« »`. Do not reword the English.
12. **Tests:** a component test renders under the English catalog: `mount(Component, props)`
    (`lib/testing/mount.ts`) does it; elsewhere `renderWithIntl(element)` or `withIntl(element)` from
    `i18n/testing.tsx`; `mount(Component, props, { locale: 'fr' })` checks the French. A test of a pure
    function that now returns a `Message` compares the message, or its English through
    `testTranslator('en')`. A test that renders a component without a provider fails with "context
    from `NextIntlClientProvider` was not found".
13. **Run the guard:** `pnpm test src/i18n`: any hardcoded string a person reads fails it.

### Shared pieces already on the catalog

- **Feature names** (the rail's): `useNavText()` in `components/shell/nav-registry.ts` gives
  `label(id)`, `description(id)` and `section(id)`; `navLabelKey(id)` is the key, for a `msg()` outside
  components. Do not add feature names to your namespace.
- **Workspace settings pages:** `useWorkspaceSettingsText()` in `components/shell/settings-nav.tsx`
  (`group(id)`, `item(id)`); the account's pages: `accountSettingsNav(label)` with `shell.accountNav`.
- **The kit's defaults** are translated (Cancel, Delete, Create, Loading…, Try again, More, Copy,
  Search…): pass a label only when yours differs. `SearchPicker`'s `noun`, `allLabel` and `ariaLabel`
  are yours to translate: its messages read "Search {noun}…", so pass the word as the sentence needs
  it (plural, lower case).
- A hook that returns label functions is memoized (`useMemo`), or it breaks the dependencies of the
  memos that use it.
- The guard does not count a catalog key written as a string (`'shell.desktopOnly.use'`); still,
  `msg(...)` or `t(...)` in each branch reads better than two bare keys.

## The guard (D8)

`guard/guard.test.ts` reads `src/` with the TypeScript parser and the epic's audit rules
(`guard/audit.ts`: JSX text, the attributes a person reads, the `label` / `title` / `description` of
config objects, `toast()` and `setError()` messages, `Error` messages, texts chosen by a condition,
sentences built from variables). It fails when any file holds a hardcoded string: the failure names the
file, the line and the string. There is no baseline (the count is zero, as of #2155): a new label in
the code fails `nexus-web-tests`. Tests, `*.testkit.ts` and `src/lib/testing/` are out of its scope.
`guard-allowlist.json` lists what is not language, each entry with its text, its reason and, when it is
one file's, its `file`; the test fails on an entry without a reason or that no longer matches anything.

## How to

- **Add a string:** a key in `messages/en.json` under your namespace, named by the place; the same key
  in `fr.json`; read it with `t('key')`. `pnpm typecheck` checks the key exists; `pnpm test` checks the
  French has it, with the same variables.
- **Add a namespace:** an object in `en.json` and `fr.json`, then
  give it to your routes with `IntlScope`. A namespace every page needs goes into `ROOT_NAMESPACES`
  (rarely: it is sent with every page).
- **Add a language on one platform:** Platform settings › Language › Add a language; no code.
- **Add a language to Nexus:** `messages/<code>.json` with the keys of `en.json` it translates, and one
  line in `languages.json` (its code and its own name). The API validates the code from the same file:
  nothing else to edit. The
  Language card, the workspace's and the organization's fields and the resolution pick it up.
- **Pseudo-language (development only):** in `next dev`, Account › Appearance › Language offers
  "Pseudo-language (development)", or set the cookie yourself: `nexus-language=en-XA` (in the browser's
  console: `document.cookie = 'nexus-language=en-XA; path=/'`, then reload). Every message of `en.json`
  shows accented, about 40 % longer and in brackets (`[Šáṽé ~]`): plain English is a text not
  translated, a missing bracket is a clipped label. A production build ignores the cookie.
  "Mirrored pseudo-language, right to left (development)" is `ar-XB`: the page right to left, the
  English words written backwards (`evaS`), as Arabic letters behave ("Right to left", below).
- **Route sweep in French or in the pseudo-language:** the responsive checks
  (`e2e/responsive.spec.ts`, Nexus `AGENTS.md` › Testing and verification) take
  `NEXUS_E2E_LANGUAGE`: `fr` sets the person's cookie, so the account must have chosen French
  (Account › Appearance: the page mirrors the account in that cookie, and an account that chose none
  clears it), `en-XA` sets the pseudo-language cookie (any account). Each screen is checked for clipped headers, toolbars and titles, for
  `<html lang>`, and saved as a screenshot under `test-results/responsive/`. From `apps/nexus/`:
  ```bash
  NEXUS_E2E_LANGUAGE=fr WEB_URL=http://localhost:<nexus-web> NEXUS_API_URL=http://localhost:<api> pnpm test:responsive
  NEXUS_E2E_LANGUAGE=en-XA WEB_URL=… NEXUS_API_URL=… pnpm test:responsive --project desktop --project phone
  ```

## Right to left (#2241)

Arabic, and any right-to-left language an administrator adds (Hebrew, Persian, Urdu…), reads Nexus
from the right: the dock, the sidebar, tables, tiles and arrows mirror. One code serves both
directions, and left to right does not move by a pixel. Decisions: epic #2241 (D1 to D9), ADR
`docs/adr/20261223_nexus_rtl.md`.

**How it works.** The direction comes from the page's language, never from a setting:
`localeDirection` (`direction.ts`, one list of right-to-left languages and scripts) gives `<html
dir>`, which the root layout renders on the server, so the first paint is laid out right. The root
provider hands it to Radix (`DirectionProvider`): menus, sub-menus, tabs and their arrow keys follow.
A component that must know it reads Radix's `useDirection()` (`@radix-ui/react-direction`); code that
holds an element asks `isRtlElement(el)` (below). Arabic letters take IBM
Plex Sans Arabic (`public/fonts/`, OFL), first in the font stack but limited to the Arabic blocks by its
`unicode-range`: Latin stays in Inter, and a page with no Arabic letter downloads none of it.

**Building a feature: right to left.**

1. **Logical sides, not left and right.** `ms-`/`me-` (not `ml-`/`mr-`), `ps-`/`pe-`, `start-`/`end-`
   (not `left-`/`right-`), `border-s`/`border-e`, `rounded-s`/`rounded-e`, `text-start`/`text-end`,
   `gap-` (not `space-x-`); in CSS `margin-inline-start`, `padding-inline-end`, `inset-inline-start`,
   `border-inline-start`, `text-align: start`; in a style object `marginInlineStart`, `insetInlineStart`.
   No `rtl:` variant where a logical class does it. A symmetric pair (`left-0 right-0`, `px-4`) and
   centring (`left-1/2 -translate-x-1/2`) are the same both ways. A header cell takes `text-start`
   itself: a `th` centres when it only inherits `start`.
2. **Icons that point a way turn by themselves:** one rule of `app/globals.css` mirrors back, next,
   open, a closed tree node, a panel's side, log in and out, reply, send (`ChevronRight`, `ArrowLeft`,
   `PanelLeft`, `LogOut`, `Send`…) by the class lucide puts on each icon (`lucide-chevron-right`), in a
   right-to-left page or island. It composes with a rotation: an open chevron still points down. Undo,
   an external link (`ArrowUpRight`), a chart, a media control are not on the list. `rtl-keep` keeps one
   as drawn; `rtl-mirror` turns another element (an icon that is not lucide's). A new directional icon
   goes on that list.
3. **Radix sides:** `align="start" | "end"` mirror, `side="left" | "right"` do not: use `side` only for
   top and bottom.
4. **Code that reads the pointer or a box** (a resize, a popover placed from `getBoundingClientRect`,
   keyboard arrows) works in screen coordinates and asks the direction: `isRtlElement(el)` (the
   browser's `:dir(rtl)`, so an island and `dir="auto"` count),
   `inlineStep(key, el)` (ArrowRight is "next" left to right, "previous" right to left),
   `startPanelDelta(dx, el)` for a column at the start of the line (`src/i18n/bidi.ts`;
   `useColumnResize`, `placeHoverTip` and `Tabs` use them).
5. **What does not mirror (D3) keeps left to right:** a figure with its unit, a ratio (`13 / 16`, which
   would read `16 / 13`), a range, a version, an identifier, a path, an email, a URL: `<Ltr>`
   (`components/ui/ltr.tsx`) in JSX, `ltrText()` for a string (an attribute, a value given to a
   message). `code`, `pre`, `kbd` and `samp` read left to right by a base rule of `globals.css`: they need
   nothing. Logs and JSON shown outside them, maps, graph and flow canvases: `dir="ltr"` on their container.
   A chart keeps time left to right (D4): `dir="ltr"` on its plot, its title and legend outside it.
   A range or a ratio written inside a message (`Rows {start}–{end} of {total}`) is isolated by the
   right-to-left translation itself, with `⁦…⁩` around it.
6. **Content keeps its own direction (D5):** a message, a document, a sheet, a name typed by someone
   follow their text (`dir="auto"` on their element); only the tool around them mirrors. A name or a
   line cut short or in a list also takes the class `own-direction`, which lines it up with its
   container (it does nothing on an element with no direction of its own). A field needs neither:
   `globals.css` handles inputs without a `dir`.
7. **Check:** `pnpm test` (the guard below) and the page in the mirrored pseudo-language.

**The guard.** `direction-guard/guard.test.ts` (in `pnpm test`) fails on anything tied to a side:
Tailwind classes in any string and in `@apply`, style properties in code, CSS declarations (a shorthand
that gives the left and the right different values too: `padding: 4px 10px 4px 30px`), and Radix
`side="left" | "right"`. A symmetric pair and a centring (`left: 50%` with `translate(-50%)`) pass.
`direction-guard/audit.ts` says what counts and what does not; it reads the files of the label guard,
`guard/audit.ts`, and the `.css` ones. There is no baseline: the count is zero (#2251).
`direction-guard/allowlist.json` names what is physical on purpose, each with its reason: a file, or one
text of a file (`left` where a box is placed from screen coordinates).

**Captures, before and after.** `e2e/rtl.spec.ts` (`playwright.rtl.config.ts`) opens the key screens
in English, French, Arabic and the mirrored pseudo-language, at a computer's, a tablet's and a phone's
size, checks `<html dir>` and compares each with
the former run's capture, kept in `test-results/rtl-before/` (git-ignored). From `apps/nexus/`, against
`abi dev up` (a development build: the pseudo-language exists only there):

```bash
export WEB_URL=http://localhost:<nexus-web> NEXUS_API_URL=http://localhost:<api>
pnpm test:rtl --update-snapshots   # on the branch the work starts from: before
pnpm test:rtl                      # after: a screen that moved fails, with expected, actual and diff
pnpm test:rtl --project 'fr-*'     # one language (setup runs with it)
```

English must not move; a mirrored screen that moved is what the change fixed, to look at. A screen
whose data changes between two runs (an agent list that arrives late) shows as moved too: run it again.

**Recipe for a new area.** On its branch:
1. add the area's screens to `ROUTES` in `e2e/rtl.spec.ts`, and take the captures before;
2. fix its files, by the checklist above, and look at each page in the mirrored pseudo-language (a
   column filter opened from a header is placed by `filterAnchor(trigger)`);
3. run the guard: nothing tied to a side is left;
4. run the captures after: English unchanged, mirrored as it should be; put both in the pull request.

## Glossary (D7)

Product nouns are decided once, for the nine other languages in `glossary.md`; the French is formal (**vouvoiement**). Nexus, ABI, Abi (the
assistant) and the names of modules stay as they are.

| English | Français |
|---|---|
| Workspace | Espace de travail |
| Organization | Organisation |
| Platform | Plateforme |
| Settings | Paramètres |
| Account | Compte |
| Profile | Profil |
| Appearance | Apparence |
| Theme | Thème |
| Language | Langue |
| Home | Accueil |
| Chat | Chat |
| Conversation | Conversation |
| Agent | Agent |
| Files | Fichiers |
| Folder | Dossier |
| Documents | Documents |
| Sheets | Feuilles de calcul |
| Slides | Présentations |
| Tasks | Tâches |
| Apps | Applications |
| Marketplace | Marketplace |
| Orchestrations | Automatisations |
| Search (noun / verb) | Recherche / Rechercher |
| Graph, Knowledge graph | Graphe, Graphe de connaissances |
| Ontology | Ontologie |
| Class, Property, Term | Classe, Propriété, Terme |
| Maps | Cartes |
| Board (view type) | Kanban |
| Lineage | Lineage |
| Datasets | Jeux de données |
| Vectors (collections) | Bases de données vectorielles (« vecteur » for an embedding itself) |
| Code | Code |
| Members, Users | Membres, Utilisateurs |
| Policies, Groups | Permissions, Groupes |
| Activity | Activité |
| Analytics (the page) | Analytique |
| API key | Clé API |
| Identity provider | Fournisseur d’identité |
| Sign in, Sign out | Se connecter, Se déconnecter |
| Upload, Download | Importer, Télécharger |
| Save, Cancel, Delete | Enregistrer, Annuler, Supprimer |

The French was reviewed by Florent (product owner) on 2026-12-21; do not reword it without asking.

## Known limits

- Every page is rendered per request (the cookies decide its language): the 54 pages `next build`
  used to prerender are now server-rendered.
- A change made by someone else reaches a person at their next page load once the server's one-minute
  cache of the workspace's and organization's language has run out (the saving browser sees it at once).
- A page outside a workspace (Account, Platform settings) follows the last workspace opened in this
  browser; a person who never opened one sees English there until they choose a language.
- The sign-in page ignores a person's cookie: on a shared computer, `/auth/login` follows the browser.
- Dates rendered on the server use the server's time zone, then the browser's once in the page.
- The API's messages stay in English (D6), as does recognising a View as refusal by its English prefix
  (`lib/view-model.ts`), until the API sends a code.
- **English kept on purpose** (the guard allowlist names each with its reason): the text export of a
  conversation, the CSV and Turtle editor samples, the API's default names (task stages and priorities,
  marketplace tiers, "New topic"), brand and format names, BFO class names, and programming errors
  for developers.
- **Labels saved by people** keep the language they were written in: saved views, Composer columns and
  SPARQL steps.
- **Shared words** (`common`): a word several areas read with the same meaning and the same French is
  one key in `common`. Words an area reads through a label table (a record of ids, a dynamic key such
  as `columns.${id}`) stay in the area's namespace: moving them means reworking that code.
- **Right to left:** Arabic and any right-to-left language an administrator adds are laid out mirrored
  ("Right to left", above); their texts are what the catalog or the administrator wrote.
- `app/global-error.tsx` (the root layout failed) reads the files: no edited text, no added language.
- **First load:** the shell's namespaces (`common`, `ui`, `shell`) travel with every page.
