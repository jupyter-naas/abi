# Nexus texts and languages changed in Platform settings, over the catalogs

- **Status:** Accepted
- **Date:** 2026-12-22
- **Relates to:** #2193 (Platform settings › Language), #2138 and #2186 (`20261221_nexus_i18n.md`).

## Context

Every text of Nexus is a key of `apps/web/messages/<code>.json`, shipped with the code, in the
languages of `languages.json`. Changing a word or adding a language took a release. The people who
run a platform want to do both from Nexus, and an upgrade must not undo what they did.

## Decision

1. **The files stay the source; the database holds an overlay.** `ui_texts` (language, key, text)
   keeps the texts changed, English included, and `ui_languages` (code, own name) the languages added
   (migration 0088). The page never writes the files. No row is the file's text.
2. **An added language starts from English** and is active at once: its catalog is the English one,
   edits included, with its own texts on top. A key not translated shows the English. It can be
   renamed, or deleted with its translations; who chose it keeps the code, which counts for nothing
   until the language comes back, so a deletion rewrites no one's settings.
3. **The web server applies the overlay at each render**, from two public API routes, since it has no
   session (as for a scope's language, #2186). The list of languages, cached a minute, carries a
   revision per language; the texts are read once per revision and merged in memory. A save changes
   the revision, and the saving browser's stamp skips the minute.
4. **A text that would break a page is refused.** It keeps the English message's variables, tags,
   select options and the plural forms its language has. The rule runs in the page, in the API and
   again when the overlay is applied, since an upgrade may change the English message. The API's is a
   port of the web's to Python, with Babel for the plural forms (CLDR, as the browser's `Intl`); one
   file of cases holds both. The `naas-abi` wheel ships `en.json` for it.
5. **An action of its own**, `nexus:UpdatePlatformLanguages` on the singleton `platform_languages`
   (IAM catalog 28): no role's, the platform admin's. Each change is a `ConfigurationChange` in the
   event log.

Not chosen: writing the JSON files (lost at the next deploy, one server only); copying the whole
catalog into the database (an upgrade's new texts would need a merge); checking a text in the browser
alone (a script's broken text would be stored, never shown, and nobody told); a client-side overlay (the first paint would show
the old text).

## Consequences

- An upgrade brings its new keys and keeps the edits. An edit its message no longer fits is not
  shown, and stays in the table with the reason until it is fixed or cleared.
- An edit does not follow a rewording of the file's text: it wins until it is cleared.
- The edited texts are readable without signing in, as the sign-in page needs its own: a label is no
  place for a secret.
- Another server's pages, and other people's, follow a save within a minute.
- An API and a web app of different versions disagree on keys at most: an unknown key is refused by
  the API, ignored by the web app.
