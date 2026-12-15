# How RoomReset works

RoomReset compares two scans of the same room, one from before it was used and one from after, and shows what changed. Everything happens in the browser: on a phone for scanning, on a phone or computer for looking at the result. See also [About RoomReset]({{ORIGIN}}/about.md).

## 1. Scan the room

Open [New scan]({{ORIGIN}}/scan) on a phone. It offers three ways to scan, best first, and starts on the best one the device supports:

- **AR** (best): the phone tracks where it is (WebXR) and shows a map of the room while you film. Walk along the walls until every side is green, then walk back to where you started. Only frames that show something new are sent. Needs Chrome on an Android phone with Google Play Services for AR. Experimental.
- **Live**: film the room while walking slowly along the walls. The server builds a rough 3D model as you go, drawn over the camera image, and a map shows your path and which directions are filmed: walk until the ring is green all around. Needs camera access on a secure (https) page.
- **Upload**: film the room in one video, walking slowly along the walls, and upload it. Any video a phone records works (MP4, MOV, WebM). The page lists the server's limits for length and resolution before you upload.

The server then builds a 3D model of the scan: a point cloud in the room's real colours.

## 2. Scan it again, and compare

After the room has been used, scan it again the same way. In [My scans]({{ORIGIN}}/scans), pick the two scans of the room to compare (or compare right after a scan, with an earlier one). The comparison runs on the server; My scans shows its progress.

## 3. See what changed

A comparison opens in the 3D viewer, switching between these views:

- **Before** and **After**: the two scans, lined up with each other.
- **Changes**: what the comparison found, each marked in 3D and listed as **moved**, **missing** or **new**. Tap a change in the list to find it in the room, or in the room to find it in the list. Changes can be renamed.
- **Objects** (comparisons of your own scans): the room object by object, before or after, with each object's state (for example moved, turned, new, gone, changed shape, hidden or not filmed).

Ways to look closer: **Orbit** (turn the room from outside), **Walk** (stand in the room and walk, with the keyboard or on-screen pad) and, for AR scans, **Measure** (pick two points and read the distance in metres). **Photos** shows where each frame was filmed; picking one moves the view there and fades in the photo.

The four [example rooms]({{ORIGIN}}/scans) are ready-made comparisons of synthetic rooms; their change counts are real results of the comparison, false detections included.

## Your scans are private

- There are no accounts. **My scans** (names, dates, which scans you kept) is stored in your browser only.
- A scan or comparison opens at `/scans/<id>`, and that address is all it takes to open it. Share it only with people who should see the room. These pages are kept out of search engines.
- A scan can be downloaded as a .zip (every file the server keeps for it), uploaded again in My scans, and deleted (with a few seconds to undo).
