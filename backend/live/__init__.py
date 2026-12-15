"""Live scan feedback: a service that guides the user while they scan, over HTTP. Owner: Vincent.

The API mounts it under /live (main.py). It shares the scan directories with the API: frames
sent to a live session are stored with `reconstruction.Scan.add_frame`, exactly like
`POST /api/scans/{id}/frames` stores them. Its features and matches (on 640 px frames) stay in
the scan's `live/live.db`; `reconstruction.process_scan` only starts from its rough model's lens.

    protocol.py  the session's messages
    feedback.py  coverage, hints and "is the scan complete", from cheap signals (no COLMAP)
    mapper.py    incremental COLMAP work: features, matches, rough sparse model
    session.py   one phone scanning one scan
    app.py       the FastAPI app and its HTTP session endpoints
    benchmark.py replays a recording at the phone's pace and measures how the feedback keeps up

See README.md.
"""
