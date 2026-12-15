import { createElement, Fragment, useSyncExternalStore } from "react";
import { readSetting, writeSetting } from "../utils/storage.js";
import coreEn from "./en.js";
import coreDe from "./de.js";
import * as newscan from "./areas/newscan.js";
import * as recording from "./areas/recording.js";
import * as scans from "./areas/scans.js";
import * as notfound from "./areas/notfound.js";
import * as viewer from "./areas/viewer.js";

// English / German.
// Every text the page shows lives in en.js and de.js under the same key, e.g. "nav.newScan".
// A component reads them with the hook:   const t = useT();   …   <h1>{t("about.title")}</h1>
// and re-renders by itself when the language changes. Code outside components (error messages
// built in api/…) can call translate("key") instead: it uses the language chosen right now.
//
// The language is <html lang="en|de">: index.html already set it once before the page was drawn
// (the saved choice, else the browser's language); this module keeps it up to date.

export const LANGUAGES = ["en", "de"];
// The language of the server's own words: the error messages, hints and processing steps the API
// sends (backend/) are English, and shown as they come. Where a page shows them, it marks them
// lang={SERVER_LANGUAGE}, so a screen reader on a German page reads them as English (WCAG 3.1.2);
// an Error from the server says so itself (.lang, api/http.js).
export const SERVER_LANGUAGE = "en";
// en.js / de.js hold the texts every page shares; areas/ one file per part of the app, each with
// both languages side by side (export const en, de).
const AREAS = [newscan, recording, scans, notfound, viewer];
const en = Object.assign({}, coreEn, ...AREAS.map((area) => area.en));
const de = Object.assign({}, coreDe, ...AREAS.map((area) => area.de));
const DICTIONARIES = { en, de };
// Dates and numbers: Swiss German for "de" (8. Dez., 14:32 · 1'234), British English for "en".
const LOCALES = { en: "en-GB", de: "de-CH" };
const KEY = "roomreset.language";

const listeners = new Set();
let current = initial();

function initial() {
  // No page around it (the node test scripts in frontend/scripts load api/* without one): English.
  if (typeof document === "undefined") return "en";
  const fromHtml = document.documentElement.lang;
  if (LANGUAGES.includes(fromHtml)) return fromHtml;
  const saved = readSetting(KEY);
  if (LANGUAGES.includes(saved)) return saved;
  return globalThis.navigator?.language?.toLowerCase().startsWith("de") ? "de" : "en";
}

export function getLanguage() {
  return current;
}

export function setLanguage(language) {
  if (!LANGUAGES.includes(language) || language === current) return;
  current = language;
  writeSetting(KEY, language);
  if (typeof document !== "undefined") document.documentElement.lang = language;
  listeners.forEach((listener) => listener());
}

function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// The locale for Intl / toLocaleString in the chosen language: date.toLocaleString(locale()).
export function locale(language = current) {
  return LOCALES[language];
}

// The language chosen now; the component re-renders when it changes.
export function useLanguage() {
  return useSyncExternalStore(subscribe, getLanguage);
}

// The text under `key` in the chosen language. {name} placeholders are filled from `values`:
//   translate("scans.count", { count: 3 })  with  "scans.count": "{count} scans"
// A key German does not have yet falls back to English, so a page is never left with a gap.
export function translate(key, values, language = current) {
  let text = DICTIONARIES[language][key] ?? en[key];
  if (text == null) {
    if (import.meta.env.DEV) console.warn(`[i18n] no text for "${key}"`);
    return key;
  }
  if (values) text = text.replace(/\{(\w+)\}/g, (match, name) => (name in values ? String(values[name]) : match));
  return text;
}

// The same, for a text with a part in another language (the server's message in a German
// sentence): `values` may hold React elements, such as <span lang="en">{message}</span>, each put
// where its {name} is. Returns an array of parts, for JSX.
export function translateParts(key, values = {}, language = current) {
  const text = DICTIONARIES[language][key] ?? en[key] ?? key;
  return text.split(/(\{\w+\})/).map((part, i) => {
    const name = /^\{(\w+)\}$/.exec(part)?.[1];
    return createElement(Fragment, { key: i }, name && name in values ? values[name] : part);
  });
}

// The hook components use: t("key", values); t.parts("key", values) for translateParts.
export function useT() {
  const language = useLanguage();
  const t = (key, values) => translate(key, values, language);
  t.parts = (key, values) => translateParts(key, values, language);
  return t;
}

// The locale, for a component that formats dates or numbers: re-renders when the language changes.
export function useLocale() {
  return locale(useLanguage());
}

// A change's name as the server gives it. Without a detected object class the server names a
// change by its size (backend/changes/names.py): those three names have a translation; any other
// name (a detector class, or one the user typed) is shown as it is.
const SIZE_NAMES = { "Small item": "change.size.small", "Chair-sized object": "change.size.chair", "Large object": "change.size.large" };
export function changeName(label, language = current) {
  return SIZE_NAMES[label] ? translate(SIZE_NAMES[label], undefined, language) : label;
}
