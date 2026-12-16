/**
 * What the profile page needs to curate a person: the name a source gave
 * them, and the request a merge dialog sends. No DOM here, so it is tested
 * with node --test (curation.test.js).
 */

// As dom.js folds, without importing it: dom.js reads the page's config.
function fold(value) {
  return String(value ?? "")
    .normalize("NFKD")
    .replace(/\p{Diacritic}/gu, "")
    .toLowerCase();
}

/** The source's name, when it is worth showing beside the label: "" otherwise. */
export function profileNameNote(person) {
  const name = String(person?.profile_name || "").trim();
  if (!name) return "";
  return fold(name).trim() === fold(person?.full_name || "").trim() ? "" : name;
}

/**
 * The two people of a preview in the order the curator chose: `kept` stays,
 * with its profile link, and `merged` is folded into it. `keep` is
 * "current" (the profile open) or "other".
 */
export function mergeSides(preview, keep = "current") {
  return keep === "other"
    ? { kept: preview.merge, merged: preview.keep }
    : { kept: preview.keep, merged: preview.merge };
}

/**
 * The body of POST …/{kept}/merge. A value equal to what the kept person
 * already shows is sent as null: nothing to change.
 */
export function mergeRequest(preview, { keep = "current", label = "", profileName = "" } = {}) {
  const { kept, merged } = mergeSides(preview, keep);
  const chosenLabel = String(label || "").trim();
  const chosenName = String(profileName || "").trim();
  return {
    slug: kept.slug,
    body: {
      other: merged.slug,
      label: chosenLabel && chosenLabel !== kept.full_name ? chosenLabel : null,
      profile_name: chosenName && chosenName !== (kept.profile_name || "") ? chosenName : null,
    },
  };
}

/** The rows of the side-by-side table: [label, kept value, merged value]. */
export const PREVIEW_COUNTS = [
  ["experience", "Experience"],
  ["education", "Education"],
  ["skills", "Skills"],
  ["certifications", "Certifications"],
  ["languages", "Languages"],
  ["recommendations", "Recommendations"],
  ["interests", "Interests"],
  ["sources", "Sources"],
  ["connections", "Connections"],
];

/** A message for a failed write, from what the API answered. */
export function curationError(error) {
  const detail = error?.detail;
  if (typeof detail === "string") return detail;
  if (detail?.message) return detail.message;
  if (error?.status === 403) return "You may not edit people in this workspace.";
  return error?.message || "The change could not be saved.";
}
