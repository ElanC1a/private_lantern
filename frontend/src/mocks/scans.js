// The built-in examples: a few fake scans that show each state of the list (processing,
// incomplete, failed) and real ones of synthetic rooms (the ready ones, see demoScan below).
//
// One "scan" here is a before/after pair of recordings of a room. On the backend that is two
// scans (POST /api/scans) plus a comparison (POST /api/comparisons); a future GET /api/scans
// would combine them. Field values follow what the backend really sends (backend/api/README.md):
//
//   status      "ready"      both recordings reconstructed and compared (backend: "ok")
//               "processing" still being built; `progress` says where
//               "incomplete" a recording needs more footage (backend: "incomplete")
//               "failed"     reconstruction or comparison gave up (backend: "failed")
//   recordings  { before, after }: video length, keyframes, frames placed in 3D, points
//               (backend: num_frames, num_registered, num_points)
//   changes     { moved, missing, new }, null unless ready
//   progress    while processing: { step, percent }; step texts as in the backend's progress.message
//   error       { code, message, hint, recording } — a backend ScanError, plus which recording
//               it is about. Codes and texts are copied from the backend.

import DEMO_ROOMS from "./demoRooms.json";
import { translate } from "../i18n";

const HOUR = 3600 * 1000;
const hoursAgo = (hours) => new Date(Date.now() - hours * HOUR).toISOString(); // the list always looks recent

// A recording as the backend reports it. The backend keeps about 2 keyframes per second, at most
// 150, and places nearly all of them. The test room gives ~75 points per frame; plainer rooms
// give fewer, so vary it a little (the same for the same video length).
export function mockRecording(seconds, placedShare = 0.97) {
  const frames = Math.min(150, Math.round(seconds * 2));
  const registered = Math.round(frames * placedShare);
  const pointsPerFrame = 55 + ((seconds * 37) % 40);
  return { durationS: seconds, frames, registered, points: Math.round(registered * pointsPerFrame) };
}

// A 1080p phone video is about 2 MB per second.
const videoMb = (...seconds) => Math.round(seconds.reduce((sum, s) => sum + s, 0) * 2.1);

export const ERRORS = {
  partial_coverage: (percent) => ({
    code: "partial_coverage",
    message: `Only ${percent}% of the frames could be placed in 3D.`,
    hint: "Film the parts where the camera lost track again: walk slowly, avoid quick turns, and keep some furniture or texture in view at all times.",
  }),
  no_reconstruction: {
    code: "no_reconstruction",
    message: "The room could not be reconstructed from these frames.",
    hint: "Start a new scan: walk slowly, keep the camera moving sideways rather than only turning on the spot, and avoid blank walls.",
  },
  alignment_failed: {
    code: "alignment_failed",
    message: "Not enough shared structure to align the scans.",
    hint: "Film both recordings the same way: same phone, similar path, the whole room.",
  },
};

function scan(fields) {
  const { before, after } = fields.recordings;
  return { sizeMb: videoMb(before.durationS, after.durationS), changes: null, progress: null, error: null, ...fields };
}

// The ready examples are real: before/after recordings of photo-like synthetic rooms
// (backend/reconstruction/demo_rooms.py) that went through the whole pipeline. Their files are
// static copies in public/demo/<room>/ and their numbers come from demoRooms.json (both written
// by scripts/export-demo.mjs), so they work without a backend. `demo` names the room.
function demoScan(room, fields) {
  const { before, after, changes } = DEMO_ROOMS[room];
  const recording = (r) => ({ durationS: Math.round(r.frames / 2), frames: r.frames, registered: r.registered, points: r.points });
  return scan({ ...fields, status: "ready", demo: room, recordings: { before: recording(before), after: recording(after) }, changes });
}

// `nameKey`: an example's name is in the language chosen when it is read (named below).
export const MOCK_SCANS = [
  demoScan("lecture-hall", { id: "a1b2c3", nameKey: "scans.example.lectureHall", createdAt: hoursAgo(3) }),
  scan({
    id: "j1k2l3",
    nameKey: "scans.example.roboticsLab",
    createdAt: hoursAgo(0.3),
    status: "processing",
    recordings: { before: mockRecording(131), after: mockRecording(122) },
    progress: { step: "After recording: placing the cameras", percent: 64 },
  }),
  demoScan("seminar-room", { id: "d4e5f6", nameKey: "scans.example.seminarRoom", createdAt: hoursAgo(26) }),
  scan({
    id: "m4n5o6",
    nameKey: "scans.example.meetingRoom",
    createdAt: hoursAgo(30),
    status: "incomplete",
    recordings: { before: mockRecording(65), after: mockRecording(41, 0.38) },
    error: { ...ERRORS.partial_coverage(38), recording: "after" },
  }),
  demoScan("student-lounge", { id: "g7h8i9", nameKey: "scans.example.studentLounge", createdAt: hoursAgo(50) }),
  scan({
    id: "s1t2u3",
    nameKey: "scans.example.libraryRoom",
    createdAt: hoursAgo(75),
    status: "failed",
    recordings: { before: mockRecording(58), after: mockRecording(61) },
    error: { ...ERRORS.alignment_failed, recording: null },
  }),
  demoScan("event-tent", { id: "p7q8r9", nameKey: "scans.example.eventTent", createdAt: hoursAgo(98) }),
  scan({
    id: "v4w5x6",
    nameKey: "scans.example.storageRoom",
    createdAt: hoursAgo(170),
    status: "failed",
    recordings: { before: mockRecording(33), after: mockRecording(29, 0) },
    error: { ...ERRORS.no_reconstruction, recording: "after" },
  }),
];

// Each example's `name` is read in the language chosen at that moment ({ ...example } copies it then,
// api/scans.js and api/viewer.js); a name the person gave it still wins (api/names.js withExampleName).
for (const example of MOCK_SCANS) {
  Object.defineProperty(example, "name", { get: () => translate(example.nameKey), enumerable: true, configurable: true });
}
