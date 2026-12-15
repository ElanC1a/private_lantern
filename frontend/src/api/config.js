// Where the backend lives.
// Locally (npm run dev / docker compose) the API is http://localhost:8000; when deployed it is on
// the same hostname with a "be." prefix. The API also serves the live scan session, under
// /live. VITE_API_URL overrides it, e.g. when that local port is taken.
const { hostname } = window.location;
const isLocal = ["localhost", "127.0.0.1"].includes(hostname);

export const API_URL = import.meta.env.VITE_API_URL ?? (isLocal ? "http://localhost:8000" : `https://be.${hostname}`);

// Who splits an uploaded video into frames (New scan, Upload mode):
//   "auto" (default) → the page splits it and uploads every frame (api/videoFrames.js) when this
//                      browser can play it; else it uploads the video and the server splits it
//   "server"         → always upload the video (PUT /api/scans/{id}/video) for the server to split
export const FRAME_SPLIT = import.meta.env.VITE_FRAME_SPLIT === "server" ? "server" : "auto";
