// localStorage that never throws. It does when storage is turned off (cookies blocked, some
// private windows, older Safari's private mode on every write): then nothing is remembered, and
// the page works all the same instead of crashing.
export function readSetting(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writeSetting(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // not remembered: the choice lasts until the page is closed
  }
}
