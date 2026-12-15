// Backend calls of the AR mode (backend/api/xr.py). Plain HTTP: the phone does the real-time
// work itself (tracking, keyframes, guidance) and only uploads frames (keyframes, and with depth
// depth-only frames between them), so there is nothing the server has to answer within a frame.
//
//   1. createXrScan()                      POST /api/xr/scans                 → { id, status: "collecting" }
//   2. uploadXrFrame(id, jpeg, meta, depth) POST /api/xr/scans/{id}/frames    (multipart: file, meta JSON, depth)
//   3. sendXrSession(id, report)           POST /api/xr/scans/{id}/session   what the phone measured
//      sendXrMap(id, map)                  POST /api/xr/scans/{id}/map       the phone's room map (roomMap.js export())
//   4. processXrScan(id)                   POST /api/xr/scans/{id}/process   → status "processing"
//   5. getScan(id) every few seconds       GET  /api/scans/{id}              as every scan (api/live.js)
//   6. getXrInfo(id)                       GET  /api/xr/scans/{id}/info      metres, size, room coverage
import { get, post } from "./http";

export const createXrScan = () => post("/api/xr/scans");
export const getXrInfo = (id) => get(`/api/xr/scans/${id}/info`);
export const sendXrSession = (id, report) => post(`/api/xr/scans/${id}/session`, report);
export const sendXrMap = (id, map) => post(`/api/xr/scans/${id}/map`, map);
export const processXrScan = (id) => post(`/api/xr/scans/${id}/process`);

// meta: { pose, projection, intrinsics, time, tracking, sharpness?, depth_size?, depth_scale?,
// depth_only?, between? } (see backend/reconstruction/xr/capture.py). depth: Uint16Array of
// millimetres, row by row, or null.
export function uploadXrFrame(id, jpeg, meta, depth) {
  const form = new FormData();
  form.append("file", jpeg, "frame.jpg");
  form.append("meta", JSON.stringify(meta));
  if (depth) form.append("depth", new Blob([depth.buffer]), "depth.bin"); // little-endian on phones
  return post(`/api/xr/scans/${id}/frames`, form);
}
