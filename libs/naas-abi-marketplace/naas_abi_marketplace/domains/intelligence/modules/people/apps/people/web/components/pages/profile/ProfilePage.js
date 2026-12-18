import {
  fetchPerson,
  fetchPersonGraph,
  fetchQueryResults,
  updatePersonLabel,
} from "../../../lib/api.js";
import { curationError, profileNameNote } from "../../../lib/curation.js";
import {
  avatarHtml,
  escapeHtml,
  flagHtml,
  formatQueryLabel,
  highlight,
  ICONS,
  orgLogoHtml,
  safeHref,
} from "../../../lib/dom.js";
import { mountGraphView } from "../../../lib/graph-view.js";
import { go, profileHref, searchHref } from "../../../lib/routes.js";
import { openMergeDialog } from "../../MergeDialog.js";
import { sectionHtml } from "../../profile/sections.js";
import { missingDatasetHtml } from "../results/ResultsPage.js";

function relatedHtml(config, related, query) {
  const people = related?.people || [];
  if (!people.length) return "";
  return `
    <section class="card profile-sidebar-card">
      <h2>More in ${escapeHtml(related.value)}</h2>
      <ul class="related">
        ${people
          .map(
            (person) => `
          <li>
            <a href="${profileHref(config, person.slug, { query })}">
              ${avatarHtml(person, "sm")}
              <span>
                <span class="related-name">${escapeHtml(person.full_name)}</span><br />
                <span class="related-headline">${escapeHtml(person.headline || "")}</span>
              </span>
            </a>
          </li>`,
          )
          .join("")}
      </ul>
    </section>`;
}

const DEFAULT_KNOWLEDGE_GRAPH = {
  iri: "http://ontology.naas.ai/graph/people",
  label: "People",
};

function resolveKnowledgeGraph(knowledgeGraph, fallback) {
  const fromApi = knowledgeGraph?.iri || knowledgeGraph?.label ? knowledgeGraph : null;
  const fromConfig = fallback?.iri || fallback?.label ? fallback : null;
  const graph = fromApi || fromConfig || DEFAULT_KNOWLEDGE_GRAPH;
  return {
    iri: graph.iri || DEFAULT_KNOWLEDGE_GRAPH.iri,
    label: graph.label || DEFAULT_KNOWLEDGE_GRAPH.label,
  };
}

/**
 * A source the graph was built from. A published page is a link; anything else
 * - an internal file, a directory extract - is named but not made clickable,
 * because it is not something a browser can open.
 */
function sourceItemHtml(item) {
  const label = escapeHtml(item.label || item.url || "");
  const url = safeHref(item.url);
  if (!url) {
    return `<li><span class="source-name">${label}</span> <span class="source-ref">${escapeHtml(item.url || "")}</span></li>`;
  }
  return `<li><a href="${escapeHtml(url)}" rel="noopener noreferrer" target="_blank">${label}</a></li>`;
}

function sourcesSidebarHtml(section, knowledgeGraph) {
  const graph = resolveKnowledgeGraph(knowledgeGraph);
  // The graph says where this page's facts are read from; the items below say
  // where the graph's facts came from. Both belong here: a profile nobody can
  // trace back is not evidence of anything, so an empty list is stated.
  const items = section?.items || [];
  const sources = items.length
    ? items.map(sourceItemHtml).join("")
    : `<li><span class="empty">${escapeHtml(
        section?.empty_text || "No source recorded for this profile.",
      )}</span></li>`;
  return `
    <section class="card profile-sidebar-card" id="section-sources">
      <h2>${escapeHtml(section?.label || "Sources")}</h2>
      <ul class="sources source-graph-list">
        <li>
          <span class="source-info-wrap">
            <span class="source-graph-name">${escapeHtml(graph.label)}</span>
            <button type="button" class="source-info" aria-label="Knowledge graph details for ${escapeHtml(
              graph.label,
            )}">i</button>
            <span class="source-info-popover" role="tooltip">
              <span class="source-info-line"><strong>Label</strong> ${escapeHtml(graph.label)}</span>
              <span class="source-info-line"><strong>Graph</strong> ${escapeHtml(graph.iri)}</span>
            </span>
          </span>
        </li>
        ${sources}
      </ul>
    </section>`;
}

function normalizeCompetencyQueries(queries) {
  return (queries || []).map((entry) => {
    const name = entry.name || entry.label || "";
    return {
      ...entry,
      name,
      label: formatQueryLabel(name),
    };
  });
}

function sparqlSidebarHtml(competencyQueries) {
  const queries = competencyQueries || [];
  const body = queries.length
    ? `<ul class="sparql-query-list">${queries
        .map(
          (entry, index) =>
            `<li><button type="button" class="sparql-query-btn" data-query-index="${index}">${escapeHtml(
              entry.label || entry.name,
            )}</button></li>`,
        )
        .join("")}</ul>`
    : `<p class="empty">No competency queries configured.</p>`;
  return `
    <section class="card profile-sidebar-card" id="section-sparql-query">
      <h2>SparqlQuery</h2>
      ${body}
    </section>`;
}

function sparqlModalShell() {
  return `
    <div class="sparql-modal" id="sparql-modal" hidden>
      <div class="sparql-modal-backdrop" data-sparql-modal-close tabindex="-1"></div>
      <div class="sparql-modal-panel" role="dialog" aria-modal="true" aria-labelledby="sparql-modal-title">
        <button type="button" class="sparql-modal-close" data-sparql-modal-close aria-label="Close">×</button>
        <p class="sparql-modal-kicker">SPARQL</p>
        <h2 class="sparql-modal-title" id="sparql-modal-title"></h2>
        <pre class="sparql-modal-query" id="sparql-modal-query"></pre>
        <div class="sparql-modal-results" id="sparql-modal-results"></div>
      </div>
    </div>`;
}

function sparqlResultsHtml(result) {
  const columns = result?.columns || [];
  const rows = result?.rows || [];
  if (!columns.length) {
    return `<p class="sparql-results-empty">No rows returned.</p>`;
  }
  const truncated = result.truncated
    ? ` (first ${rows.length} shown)`
    : "";
  const head = `<tr>${columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("")}</tr>`;
  const body = rows
    .map(
      (row) =>
        `<tr>${row
          .map((cell) => `<td>${escapeHtml(cell ?? "")}</td>`)
          .join("")}</tr>`,
    )
    .join("");
  return `
    <h3 class="sparql-results-title">Results</h3>
    <p class="sparql-results-meta">${result.row_count} row${result.row_count === 1 ? "" : "s"}${escapeHtml(truncated)}</p>
    <div class="sparql-results-scroll">
      <table class="sparql-results-table">
        <thead>${head}</thead>
        <tbody>${body}</tbody>
      </table>
    </div>`;
}

function wireSparqlModal(view, competencyQueries, slug) {
  const modal = view.querySelector("#sparql-modal");
  if (!modal || !competencyQueries?.length) return;

  const titleEl = modal.querySelector("#sparql-modal-title");
  const queryEl = modal.querySelector("#sparql-modal-query");
  const resultsEl = modal.querySelector("#sparql-modal-results");
  const closeButtons = modal.querySelectorAll("[data-sparql-modal-close]");
  let lastFocus = null;
  let runToken = 0;

  const close = () => {
    modal.hidden = true;
    document.body.classList.remove("sparql-modal-open");
    if (lastFocus && typeof lastFocus.focus === "function") {
      lastFocus.focus();
    }
  };

  const open = async (index) => {
    const entry = competencyQueries[Number(index)];
    if (!entry) return;
    lastFocus = document.activeElement;
    titleEl.textContent = entry.label || entry.name;
    const kicker = modal.querySelector(".sparql-modal-kicker");
    if (kicker) {
      kicker.textContent = "SPARQL";
    }
    queryEl.textContent = entry.text;
    resultsEl.innerHTML = `<p class="sparql-results-status">Running query…</p>`;
    modal.hidden = false;
    document.body.classList.add("sparql-modal-open");
    modal.querySelector(".sparql-modal-close")?.focus();

    const token = ++runToken;
    try {
      const result = await fetchQueryResults(slug, entry.name);
      if (token !== runToken) return;
      resultsEl.innerHTML = sparqlResultsHtml(result);
    } catch {
      if (token !== runToken) return;
      resultsEl.innerHTML = `<p class="sparql-results-empty">Could not run this query on the knowledge graph.</p>`;
    }
  };

  view.addEventListener("click", (event) => {
    const button = event.target.closest(".sparql-query-btn");
    if (!button || !view.contains(button)) return;
    event.preventDefault();
    open(button.dataset.queryIndex);
  });

  closeButtons.forEach((button) => button.addEventListener("click", close));

  modal.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      close();
    }
  });
}

/**
 * Under the name: the name the person's LinkedIn export gave, when they are
 * shown under another one, and the curator's actions.
 */
function curationHtml(person) {
  const note = profileNameNote(person);
  const noteHtml = note
    ? `<p class="intro-profile-name">LinkedIn name: <span>${escapeHtml(note)}</span></p>`
    : "";
  if (!person.permissions?.curate) return noteHtml;
  return `${noteHtml}
    <div class="intro-curation">
      <button type="button" class="button secondary" data-edit-label>Edit name</button>
      <button type="button" class="button secondary" data-merge>Merge a duplicate…</button>
    </div>
    <form class="label-edit" hidden>
      <label><span>Name shown</span>
        <input type="text" name="label" maxlength="200" required value="${escapeHtml(person.full_name || "")}" />
      </label>
      <div class="actions">
        <button type="submit" class="button">Save</button>
        ${
          person.label_edited
            ? `<button type="button" class="button secondary" data-reset-label>Use the imported name</button>`
            : ""
        }
        <button type="button" class="button secondary" data-cancel-label>Cancel</button>
      </div>
      <p class="label-edit-status stats" role="status"></p>
    </form>`;
}

/** Re-render the page the hash points at (after a change was saved). */
function reloadPage() {
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

function wireCuration(view, person, config, query) {
  if (!person.permissions?.curate) return;
  const form = view.querySelector(".label-edit");
  const actions = view.querySelector(".intro-curation");
  const status = form.querySelector(".label-edit-status");
  const input = form.querySelector('input[name="label"]');

  const save = async (label) => {
    status.textContent = "Saving…";
    try {
      await updatePersonLabel(person.slug, label);
      reloadPage();
    } catch (error) {
      status.textContent = curationError(error);
    }
  };

  actions.addEventListener("click", (event) => {
    if (event.target.closest("[data-edit-label]")) {
      form.hidden = false;
      input.focus();
      input.select();
    }
    if (event.target.closest("[data-merge]")) {
      openMergeDialog(person, {
        onMerged: (slug) => {
          const href = profileHref(config, slug, { query });
          if (window.location.hash === href) reloadPage();
          else go(href);
        },
      });
    }
  });
  form.addEventListener("click", (event) => {
    if (event.target.closest("[data-cancel-label]")) {
      form.hidden = true;
      input.value = person.full_name || "";
      status.textContent = "";
    }
    if (event.target.closest("[data-reset-label]")) save("");
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const label = input.value.trim();
    if (!label || label === person.full_name) {
      form.hidden = true;
      return;
    }
    save(label);
  });
}

/** Email, phone and LinkedIn under the place line, each only when the person has it. */
function contactHtml(contact) {
  if (!contact?.length) return "";
  const items = contact
    .map((item) => {
      const external = item.field === "linkedin_url";
      const text = external ? item.label : item.value;
      const href = safeHref(item.href, { contact: true });
      if (!href) {
        return `<li class="contact-item"><span>${escapeHtml(text)}</span></li>`;
      }
      return `<li class="contact-item">
        <a class="contact-link" href="${escapeHtml(href)}"
           ${external ? 'target="_blank" rel="noopener noreferrer"' : ""}
           aria-label="${escapeHtml(`${item.label}: ${item.value}`)}">
          ${ICONS[item.field] || ICONS.link}<span>${escapeHtml(text)}</span>
        </a>
      </li>`;
    })
    .join("");
  return `<ul class="intro-contact" aria-label="Contact">${items}</ul>`;
}

const VIEWS = [
  { id: "resume", label: "Resume" },
  { id: "graph", label: "Graph" },
];

function viewSwitchHtml() {
  return `<div class="profile-view-switch" role="group" aria-label="Profile view">
    ${VIEWS.map(
      (item) => `<button type="button" class="profile-view-option" data-view="${item.id}"
        aria-pressed="${item.id === "resume"}">${item.label}</button>`,
    ).join("")}
  </div>`;
}

/** Mount the person graph page for one person. Returns the page's disposer. */
function mountPersonGraph(host, slug) {
  host.innerHTML = `<p class="stats profile-graph-status">Loading graph…</p>`;
  return mountGraphView(host, () => fetchPersonGraph(slug));
}

function notFoundHtml(config, slug) {
  return `
    <div class="results">
      <div class="empty-state">
        <h2>No profile for “${escapeHtml(slug)}”</h2>
        <p>The link may be out of date, or that person may not be in this directory.</p>
        <p><a class="chip" href="${searchHref(config, {})}">Browse everyone</a></p>
      </div>
    </div>`;
}

export async function mountProfile(view, { config, params, slug }) {
  const configKnowledgeGraph = config?.knowledge_graph;
  const query = params.get("q") || "";
  view.innerHTML = `<div class="profile"><p class="stats">Loading…</p></div>`;

  let person;
  try {
    person = await fetchPerson(slug);
  } catch (error) {
    view.innerHTML =
      error.detail?.error === "missing_dataset"
        ? `<div class="results">${missingDatasetHtml(error.detail)}</div>`
        : notFoundHtml(config, slug);
    return { showTopbarSearch: true, query, title: config.brand?.name };
  }

  // A link to a person merged into another one opened the person kept: show
  // their address, without loading the page again.
  if (person.slug && person.slug !== slug) {
    slug = person.slug;
    window.history.replaceState(
      window.history.state,
      "",
      `${window.location.pathname}${window.location.search}${profileHref(config, slug, { query })}`,
    );
  }

  const tokens = query
    ? query
        .normalize("NFKD")
        .replace(/\p{Diacritic}/gu, "")
        .toLowerCase()
        .split(/[^a-z0-9+]+/)
        .filter(Boolean)
    : [];

  const sections = person.sections || [];
  const competencyQueries = normalizeCompetencyQueries(person.competency_queries);
  const knowledgeGraph = resolveKnowledgeGraph(person.knowledge_graph, configKnowledgeGraph);
  const sideIds = new Set(["sources"]);
  const mainSections = sections.filter((section) => !sideIds.has(section.id));
  const sourcesSection = sections.find((section) => section.id === "sources");
  const place = [person.organization, ...(person.place || [])].filter(Boolean);

  view.innerHTML = `
    <div class="profile">
      <div class="profile-graph" hidden></div>
      <div class="profile-columns">
        <div class="profile-main">
          <div class="intro">
            <div class="intro-cover" aria-hidden="true"></div>
            <div class="intro-body">
            ${avatarHtml(person, "md").replace("avatar-md", "avatar-md intro-photo")}
            <h1 class="intro-name">${highlight(person.full_name, tokens)}</h1>
            ${curationHtml(person)}
            <p class="intro-headline">${highlight(person.headline || "", tokens)}</p>
            <p class="intro-place">${flagHtml(person.country_code)}${ICONS.place}
              ${orgLogoHtml(person.organization, person.organization_logo)}
              <span>${escapeHtml(place.join(" · "))}</span></p>
            ${contactHtml(person.contact)}
            ${person.quote ? `<p class="intro-quote">${highlight(person.quote, tokens)}</p>` : ""}
            ${
              person.facts?.length
                ? `<dl class="facts">${person.facts
                    .map(
                      (fact) => `<div class="fact">
                        <dt class="fact-label">${escapeHtml(fact.label)}</dt>
                        <dd class="fact-value">${escapeHtml(fact.value)}</dd>
                      </div>`,
                    )
                    .join("")}</dl>`
                : ""
            }
            </div>
          </div>
          ${mainSections.map((section) => sectionHtml(section, tokens)).join("")}
        </div>
        <aside class="profile-sidebar" aria-label="Profile sidebar">
          ${sourcesSidebarHtml(sourcesSection, knowledgeGraph)}
          ${sparqlSidebarHtml(competencyQueries)}
          ${relatedHtml(config, person.related, query)}
        </aside>
      </div>
      ${sparqlModalShell()}
    </div>`;

  wireSparqlModal(view, competencyQueries, slug);
  wireCuration(view, person, config, query);

  const profileEl = view.querySelector(".profile");
  const columnsEl = view.querySelector(".profile-columns");
  const graphEl = view.querySelector(".profile-graph");
  let disposeGraph = null;
  let switchToken = 0;

  async function showView(next) {
    const token = ++switchToken;
    for (const button of switchEl.querySelectorAll(".profile-view-option")) {
      button.setAttribute("aria-pressed", String(button.dataset.view === next));
    }
    const graph = next === "graph";
    profileEl.classList.toggle("is-graph-view", graph);
    columnsEl.hidden = graph;
    graphEl.hidden = !graph;
    if (!graph) {
      // The canvas sizes itself when it mounts, so it is rebuilt on each visit
      // rather than kept alive while hidden.
      disposeGraph?.();
      disposeGraph = null;
      graphEl.innerHTML = "";
      return;
    }
    try {
      const dispose = await mountPersonGraph(graphEl, slug);
      if (token !== switchToken) return dispose?.();
      disposeGraph = dispose;
    } catch (error) {
      if (token !== switchToken) return;
      graphEl.innerHTML =
        error.detail?.error === "missing_dataset"
          ? missingDatasetHtml(error.detail)
          : `<div class="empty-state error-block"><h2>Could not load the graph</h2>
             <p>${escapeHtml(error.message)}</p></div>`;
    }
  }

  // The switch lives in the topbar, which the shell owns; the page builds it and
  // hands it over as state.topbarEnd.
  const switchHost = document.createElement("div");
  switchHost.innerHTML = viewSwitchHtml();
  const switchEl = switchHost.firstElementChild;
  switchEl.addEventListener("click", (event) => {
    const button = event.target.closest(".profile-view-option");
    if (!button || button.getAttribute("aria-pressed") === "true") return;
    showView(button.dataset.view);
  });

  return {
    showTopbarSearch: true,
    query,
    title: `${person.full_name} · ${config.brand?.name}`,
    topbarEnd: switchEl,
    teardown: () => {
      switchToken += 1;
      disposeGraph?.();
    },
  };
}
