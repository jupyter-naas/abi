import assert from "node:assert/strict";
import { test } from "node:test";

import { curationError, mergeRequest, mergeSides, profileNameNote } from "./curation.js";

const PREVIEW = {
  keep: { slug: "jane", full_name: "Jane Doe", profile_name: "Jane Doe" },
  merge: { slug: "jane_2", full_name: "Jane D.", profile_name: "Jane D." },
  choices: { label: ["Jane Doe", "Jane D."], profile_name: ["Jane Doe", "Jane D."] },
};

test("the source name shows only when it differs from the label", () => {
  assert.equal(profileNameNote({ full_name: "Jane Doe", profile_name: "Jane Doe" }), "");
  assert.equal(profileNameNote({ full_name: "Jane Doe", profile_name: "jane doe" }), "");
  assert.equal(profileNameNote({ full_name: "Jane Doe-Martin", profile_name: "Jane Doe" }), "Jane Doe");
  assert.equal(profileNameNote({ full_name: "Jane", profile_name: null }), "");
});

test("keeping the other person swaps the sides", () => {
  assert.equal(mergeSides(PREVIEW).kept.slug, "jane");
  assert.equal(mergeSides(PREVIEW, "other").kept.slug, "jane_2");
  assert.equal(mergeSides(PREVIEW, "other").merged.slug, "jane");
});

test("a merge sends only the values that change the person kept", () => {
  assert.deepEqual(mergeRequest(PREVIEW, { label: "Jane Doe", profileName: "Jane Doe" }), {
    slug: "jane",
    body: { other: "jane_2", label: null, profile_name: null },
  });
  assert.deepEqual(mergeRequest(PREVIEW, { label: " Jane Doe-Martin ", profileName: "Jane D." }), {
    slug: "jane",
    body: { other: "jane_2", label: "Jane Doe-Martin", profile_name: "Jane D." },
  });
  assert.deepEqual(mergeRequest(PREVIEW, { keep: "other", label: "Jane Doe" }), {
    slug: "jane_2",
    body: { other: "jane", label: "Jane Doe", profile_name: null },
  });
});

test("a failed write says why", () => {
  assert.equal(curationError({ detail: "No profile for x" }), "No profile for x");
  assert.equal(curationError({ status: 403 }), "You may not edit people in this workspace.");
  assert.equal(curationError({ message: "boom" }), "boom");
});
