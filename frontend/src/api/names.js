// Names a person gave to the objects of a scan ("Object" → "Red chair").
//
// The server does not store them: they are kept in this browser (localStorage), like the sort
// order of My scans. So a name shows on this device only, and is gone if the site's data is cleared.
//
// Stored as { [listId]: { [index]: name } }. A list is one scan's changes ("changes:<scan id>")
// or one twin comparison's objects ("twin:<comparison id>"); the index is the object's place in it.
import { useState } from "react";

const KEY = "roomreset.names";
const NONE = {};

function load() {
  try {
    return JSON.parse(localStorage.getItem(KEY)) ?? {};
  } catch {
    return {};
  }
}

// The names of one list, and a function to change one: rename(index, name).
// An empty name removes it, so the object shows its original name again.
// With no listId yet (the list is still loading) there are no names.
export function useNames(listId) {
  const [all, setAll] = useState(load);

  function rename(index, name) {
    const names = { ...all[listId] };
    if (name.trim()) names[index] = name.trim();
    else delete names[index];
    const next = { ...all, [listId]: names };
    setAll(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
    } catch {
      // storage blocked: the name lasts until the page is closed
    }
  }

  return [(listId && all[listId]) || NONE, rename];
}

// A copy of `items` where the renamed ones carry their new name as `label`.
export function withNames(items, names) {
  return items.map((item, i) => (names[i] ? { ...item, label: names[i] } : item));
}

// The built-in examples can be renamed too. They are not in the library (library.js), so their
// new names are kept here, as one more list: "examples", with the example's id as the index.
const EXAMPLES = "examples";

// The example as it is called now: with the person's name for it, if they gave one.
export function withExampleName(example) {
  const name = load()[EXAMPLES]?.[example.id];
  return name ? { ...example, name } : example;
}

// Renames a built-in example; an empty name brings its original name back.
export function renameExample(id, name) {
  const all = load();
  const names = { ...all[EXAMPLES] };
  if (name.trim()) names[id] = name.trim();
  else delete names[id];
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...all, [EXAMPLES]: names }));
  } catch {
    // storage blocked: the name is not kept
  }
}

// Forgets the names of these lists, e.g. of a deleted scan ("changes:<scan id>"). Pages opened
// later read them again, so this is for when the scan is gone, not for a page showing it.
export function forgetNames(listIds) {
  const all = load();
  if (!listIds.some((id) => id in all)) return;
  listIds.forEach((id) => delete all[id]);
  try {
    localStorage.setItem(KEY, JSON.stringify(all));
  } catch {
    // storage blocked: nothing was kept either
  }
}
