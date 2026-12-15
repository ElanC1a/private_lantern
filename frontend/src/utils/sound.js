// Little UI sounds, made in code with the Web Audio API (no audio files to download).
//
// Browsers only allow sound after the user has clicked or tapped something on the page
// (the "autoplay policy"). Before that, the sounds below are silently skipped.

let ctx = null;

function audio() {
  if (!ctx) {
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (!AudioContext) return null;
    ctx = new AudioContext();
  }
  if (ctx.state === "suspended") ctx.resume(); // works only after a click/tap; harmless otherwise
  return ctx.state === "running" ? ctx : null;
}

// One short tone: `freq` falls to `freqEnd` over `length` seconds while the volume fades out.
function tone(ac, { at = 0, freq, freqEnd = freq, length = 0.12, volume = 0.2, type = "sine" }) {
  const start = ac.currentTime + at;
  const osc = ac.createOscillator();
  const gain = ac.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(freq, start);
  osc.frequency.exponentialRampToValueAtTime(freqEnd, start + length);
  // fade in over 5 ms (a hard start clicks), then fade out
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.exponentialRampToValueAtTime(volume, start + 0.005);
  gain.gain.exponentialRampToValueAtTime(0.0001, start + length);
  osc.connect(gain).connect(ac.destination);
  osc.start(start);
  osc.stop(start + length + 0.02);
}

// A soft "pop", like a bubble. `pitch` > 1 makes it higher.
export function playPop(pitch = 1) {
  const ac = audio();
  if (!ac) return;
  tone(ac, { freq: 900 * pitch, freqEnd: 280 * pitch, length: 0.09, volume: 0.25 });
}

// A friendly two-note chime for "your scan is ready".
export function playDone() {
  const ac = audio();
  if (!ac) return;
  tone(ac, { at: 0, freq: 880, length: 0.35, volume: 0.15, type: "triangle" }); // A5
  tone(ac, { at: 0.14, freq: 1318.5, length: 0.6, volume: 0.15, type: "triangle" }); // E6
}

// A low two-note "something went wrong".
export function playError() {
  const ac = audio();
  if (!ac) return;
  tone(ac, { at: 0, freq: 392, length: 0.25, volume: 0.15, type: "triangle" }); // G4
  tone(ac, { at: 0.16, freq: 311, length: 0.4, volume: 0.15, type: "triangle" }); // D#4
}

// Call this from a click handler (e.g. "Start scan") so the browser lets us play sound and
// show notifications later, when the scan finishes and nobody is clicking anymore.
export function prepareNotifications() {
  audio();
  if ("Notification" in window && Notification.permission === "default") {
    Notification.requestPermission();
  }
}

// The scan finished: play a sound and, if the user is in another tab or app,
// show a system notification. Clicking the notification brings this tab back.
export function notifyScanDone({ ok = true, title, body } = {}) {
  ok ? playDone() : playError();

  if (!document.hidden || !("Notification" in window) || Notification.permission !== "granted") return;
  const notification = new Notification(title ?? (ok ? "Your scan is ready" : "Scan failed"), {
    body: body ?? (ok ? "Open RoomReset to see what changed." : "Open RoomReset to see what went wrong."),
    tag: "roomreset-scan", // a newer notification replaces an older one instead of stacking
  });
  notification.onclick = () => {
    window.focus();
    notification.close();
  };
}
