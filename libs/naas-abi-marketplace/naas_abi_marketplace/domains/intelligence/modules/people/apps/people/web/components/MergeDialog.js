/**
 * "Merge a duplicate": pick the other record of the person open, see both side
 * by side, choose which one stays and which name it is shown under, then merge.
 *
 * Shown only to a viewer who may curate this workspace's directory (the
 * profile's permissions.curate). The API decides again on every write.
 */

import { fetchMergePreview, fetchSuggestions, mergePeople } from "../lib/api.js";
import { PREVIEW_COUNTS, curationError, mergeRequest, mergeSides } from "../lib/curation.js";
import { avatarHtml, escapeHtml } from "../lib/dom.js";

const SEARCH_DELAY_MS = 200;

function shellHtml(person) {
  return `
    <div class="sparql-modal merge-dialog" hidden>
      <div class="sparql-modal-backdrop" data-close tabindex="-1"></div>
      <div class="sparql-modal-panel" role="dialog" aria-modal="true" aria-labelledby="merge-dialog-title">
        <button type="button" class="sparql-modal-close" data-close aria-label="Close">×</button>
        <p class="sparql-modal-kicker">Merge a duplicate</p>
        <h2 class="sparql-modal-title" id="merge-dialog-title">${escapeHtml(person.full_name)}</h2>
        <div class="merge-dialog-pick">
          <label class="merge-dialog-search">
            <span>Find the other record of this person</span>
            <input type="search" autocomplete="off" placeholder="Name" />
          </label>
          <ul class="merge-dialog-candidates"></ul>
        </div>
        <form class="merge-dialog-preview" hidden></form>
        <p class="merge-dialog-status stats" role="status"></p>
      </div>
    </div>`;
}

function candidateHtml(person) {
  return `<li><button type="button" class="merge-dialog-candidate" data-slug="${escapeHtml(person.slug)}">
    ${avatarHtml(person, "sm")}
    <span><span class="related-name">${escapeHtml(person.full_name)}</span><br />
      <span class="related-headline">${escapeHtml(person.headline || "")}</span></span>
  </button></li>`;
}

function radio(name, value, label, checked) {
  return `<label class="merge-dialog-choice"><input type="radio" name="${name}" value="${escapeHtml(value)}"${
    checked ? " checked" : ""
  } /> ${escapeHtml(label)}</label>`;
}

function previewHtml(preview) {
  const { keep, merge, after, choices } = preview;
  const cell = (value) => `<td>${escapeHtml(value ?? "")}</td>`;
  const rows = [
    ["Name", keep.full_name, merge.full_name, after.full_name],
    ["LinkedIn name", keep.profile_name, merge.profile_name, after.profile_name],
    ["Headline", keep.headline, merge.headline, after.headline],
    ["Organization", keep.organization, merge.organization, after.organization],
    ...PREVIEW_COUNTS.map(([id, label]) => [
      label,
      keep.counts?.[id] ?? 0,
      merge.counts?.[id] ?? 0,
      after.counts?.[id] ?? 0,
    ]),
  ];
  const labels = choices.label || [];
  const names = choices.profile_name || [];
  return `
    <table class="sparql-results-table merge-dialog-table">
      <thead><tr><th></th><th>This profile</th><th>The other record</th><th>After the merge</th></tr></thead>
      <tbody>${rows
        .map(([label, ...values]) => `<tr><th scope="row">${escapeHtml(label)}</th>${values.map(cell).join("")}</tr>`)
        .join("")}</tbody>
    </table>
    <fieldset class="merge-dialog-field">
      <legend>Which record stays</legend>
      ${radio("keep", "current", `This profile (${keep.slug})`, true)}
      ${radio("keep", "other", `The other record (${merge.slug})`, false)}
      <p class="stats">Links to the other one will open the one that stays.</p>
    </fieldset>
    <fieldset class="merge-dialog-field">
      <legend>Name shown</legend>
      ${labels.map((value, index) => radio("label", value, value, index === 0)).join("")}
      <label class="merge-dialog-choice"><input type="radio" name="label" value="__custom__" />
        <input type="text" name="label_custom" maxlength="200" placeholder="Another name" /></label>
    </fieldset>
    ${
      names.length > 1
        ? `<fieldset class="merge-dialog-field">
      <legend>LinkedIn name kept</legend>
      ${names.map((value, index) => radio("profile_name", value, value, index === 0)).join("")}
    </fieldset>`
        : ""
    }
    <div class="actions">
      <button type="button" class="button secondary" data-back>Choose someone else</button>
      <button type="submit" class="button">Merge</button>
    </div>`;
}

/**
 * Open the dialog for `person` (the profile payload). `onMerged(slug)` is
 * called with the slug of the person kept.
 */
export function openMergeDialog(person, { onMerged }) {
  const holder = document.createElement("div");
  holder.innerHTML = shellHtml(person);
  const modal = holder.firstElementChild;
  document.body.append(modal);
  const input = modal.querySelector(".merge-dialog-search input");
  const list = modal.querySelector(".merge-dialog-candidates");
  const pick = modal.querySelector(".merge-dialog-pick");
  const form = modal.querySelector(".merge-dialog-preview");
  const status = modal.querySelector(".merge-dialog-status");
  let preview = null;
  let timer = null;
  let token = 0;

  const close = () => {
    clearTimeout(timer);
    modal.remove();
    document.body.classList.remove("sparql-modal-open");
  };

  const search = async () => {
    const query = input.value.trim();
    const mine = ++token;
    if (!query) {
      list.innerHTML = "";
      return;
    }
    try {
      const { suggestions } = await fetchSuggestions(query);
      if (mine !== token) return;
      const others = (suggestions || []).filter((item) => item.slug !== person.slug);
      list.innerHTML = others.length
        ? others.map(candidateHtml).join("")
        : `<li class="stats">Nobody else matches.</li>`;
    } catch (error) {
      if (mine === token) status.textContent = curationError(error);
    }
  };

  const showPreview = async (other) => {
    status.textContent = "Comparing…";
    try {
      preview = await fetchMergePreview(person.slug, other);
      form.innerHTML = previewHtml(preview);
      pick.hidden = true;
      form.hidden = false;
      status.textContent = "";
    } catch (error) {
      status.textContent = curationError(error);
    }
  };

  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(search, SEARCH_DELAY_MS);
  });
  list.addEventListener("click", (event) => {
    const button = event.target.closest(".merge-dialog-candidate");
    if (button) showPreview(button.dataset.slug);
  });
  form.addEventListener("click", (event) => {
    if (event.target.closest("[data-back]")) {
      form.hidden = true;
      pick.hidden = false;
      preview = null;
      input.focus();
    }
  });
  form.addEventListener("change", (event) => {
    // Typing another name picks it.
    if (event.target.name === "label_custom") {
      form.querySelector('input[name="label"][value="__custom__"]').checked = true;
    }
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!preview) return;
    const data = new FormData(form);
    const keep = data.get("keep") || "current";
    const label =
      data.get("label") === "__custom__" ? data.get("label_custom") : data.get("label");
    const { kept, merged } = mergeSides(preview, keep);
    const request = mergeRequest(preview, {
      keep,
      label,
      profileName: data.get("profile_name") || "",
    });
    const submit = form.querySelector('button[type="submit"]');
    submit.disabled = true;
    status.textContent = `Merging ${merged.full_name} into ${kept.full_name}…`;
    try {
      const result = await mergePeople(request.slug, request.body);
      close();
      onMerged(result.slug);
    } catch (error) {
      submit.disabled = false;
      status.textContent = curationError(error);
    }
  });
  modal.addEventListener("click", (event) => {
    if (event.target.closest("[data-close]")) close();
  });
  modal.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });

  modal.hidden = false;
  document.body.classList.add("sparql-modal-open");
  input.focus();
  return close;
}
