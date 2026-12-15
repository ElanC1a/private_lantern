// What this device and browser can do, asked of the browser itself (feature detection) rather
// than guessed from its name. Used to recommend a way to scan (pages/Scan.jsx) and to say why
// another way is not offered. Every answer is { ok, why? }: `why` is a sentence for the page.
import { translate } from "../i18n";

// An answer that cannot: `why` is read in the language chosen when it is shown (a getter), and
// `reason` says the kind for code ("https", "noCamera").
const no = (key, fields = {}) => ({
  ok: false,
  ...fields,
  get why() {
    return translate(key);
  },
});

// A page may only use the camera in a "secure context": https, or localhost.
export function cameraSupport() {
  if (!window.isSecureContext) return no("newscan.device.cameraHttps", { reason: "https" });
  if (!navigator.mediaDevices?.getUserMedia) return no("newscan.device.cameraNoBrowser");
  return { ok: true };
}

// The camera, asked a little further without a prompt: whether this site was refused it before
// (Permissions API; Firefox cannot be asked for "camera" and throws), and whether the device has
// one at all. Before the first permission the device list is anonymous but still says which kinds
// there are; an empty list (some browsers before a permission) says nothing, so it counts as "maybe".
export async function cameraAvailability() {
  const basic = cameraSupport();
  if (!basic.ok) return basic;
  try {
    const permission = await navigator.permissions?.query({ name: "camera" });
    if (permission?.state === "denied") {
      return no("newscan.device.cameraBlocked", { blocked: true });
    }
  } catch {
    // this browser cannot be asked: the camera prompt will tell
  }
  try {
    const devices = await navigator.mediaDevices.enumerateDevices?.();
    if (devices?.length && !devices.some((d) => d.kind === "videoinput")) return no("newscan.device.noCamera", { reason: "noCamera" });
  } catch {
    // not answered: the camera prompt will tell
  }
  return { ok: true };
}

// WebXR with AR and the camera image: today Chrome on Android with Google Play Services for AR.
// The same session as components/xr/xrSession.js asks for, checked without loading the XR chunk:
//   - navigator.xr: WebXR at all (only on https; not in Safari or Firefox on phones)
//   - isSessionSupported("immersive-ar"): an AR session on this device (ARCore installed)
//   - XRWebGLBinding.getCameraImage: the camera image inside the session ("camera-access"), which
//     the scan is made of; a headset browser can have AR without it
//   - XRFrame.getDepthInformation: the depth API, used when the phone has a depth sensor. Whether
//     it has one is only known once the session runs, so `depth` is "maybe", never a promise.
// Some browsers never answer isSessionSupported; after 1.5 s that counts as "no", so the page does
// not stay on "Checking…" forever.
export async function arSupport() {
  if (!window.isSecureContext) return no("newscan.device.arHttps", { reason: "https" });
  if (!navigator.xr) return no("newscan.device.arNoBrowser");
  let supported = false;
  try {
    const noAnswer = new Promise((resolve) => setTimeout(resolve, 1500, false));
    supported = await Promise.race([navigator.xr.isSessionSupported("immersive-ar"), noAnswer]);
  } catch {
    // asking is itself refused on some browsers: the same as "no"
  }
  if (!supported) return no("newscan.device.arNoDevice");
  if (typeof XRWebGLBinding === "undefined" || !("getCameraImage" in XRWebGLBinding.prototype)) {
    return no("newscan.device.arNoCameraImage");
  }
  const depth = typeof XRFrame !== "undefined" && "getDepthInformation" in XRFrame.prototype;
  return { ok: true, depth };
}

// A phone or tablet: the main way to point is a finger. Scanning means walking through the room.
export const isHandheld = () => window.matchMedia?.("(pointer: coarse)").matches ?? false;

// Can the 3D viewer draw at all? Very old or locked-down browsers have no WebGL, and a GPU that is
// blocklisted gives no context either. three.js draws with WebGL 2 only (since r163): a browser
// with WebGL 1 alone got past a check for either, then the viewer crashed into "the graphics card
// may have stopped it" instead of saying it cannot draw 3D.
// Asked once per page load: making a WebGL context waits for the graphics process (it showed as
// the longest task of switching to Live on New scan), and the test context is let go at once,
// so it does not count against the browser's few live contexts.
let webgl;
export function hasWebGL() {
  if (webgl !== undefined) return webgl;
  try {
    const canvas = document.createElement("canvas");
    const gl = canvas.getContext("webgl2");
    webgl = Boolean(gl);
    gl?.getExtension("WEBGL_lose_context")?.loseContext();
  } catch {
    webgl = false;
  }
  return webgl;
}

// An error from getUserMedia (a DOMException with a `name`) in words, with what to do about it.
export function cameraError(err) {
  const say = (key) => Object.assign(new Error(translate(key)), { hint: translate(`${key}Hint`) });
  switch (err?.name) {
    case "NotAllowedError":
    case "SecurityError":
      return say("newscan.device.cameraNotAllowed");
    case "NotFoundError":
    case "OverconstrainedError":
      return say("newscan.device.cameraNotFound");
    case "NotReadableError":
    case "AbortError":
      return say("newscan.device.cameraNotReadable");
    default:
      return err;
  }
}

// An error from requesting the AR session in words.
export function arError(err) {
  const say = (key) => Object.assign(new Error(translate(key)), { hint: translate(`${key}Hint`) });
  switch (err?.name) {
    case "NotSupportedError":
      return say("newscan.device.arNotSupported");
    case "NotAllowedError":
    case "SecurityError":
      return say("newscan.device.arNotAllowed");
    case "InvalidStateError":
      return say("newscan.device.arInvalidState");
    default:
      return err;
  }
}
