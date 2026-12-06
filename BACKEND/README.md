# Drone Security System

A dependency-light Python/SQLite system for ingesting docked-drone frames, resolving
entities, persisting events and alerts, and answering structured history queries.

## Run

```bash
cd FRONTEND
npm install
cd ../BACKEND
python3 -m drone_security --host 127.0.0.1 --port 8123 --database /tmp/drone_security.db
```

The backend serves the frontend and API from the same port. On first startup,
three clearly identified demo frames are added only when the database has no
frames; existing records are left unchanged. The default database is
`/tmp/drone_security.db`.

Open `http://127.0.0.1:8123` to use the dashboard. **Live footage** is the
primary page and plays a browser-accessible HLS playlist entered in the page;
the HLS URL is used only by the browser and is not stored by the backend. The
HLS host must permit browser access (CORS). No stream URL or physical camera
connection is preconfigured.

The **Video demo** remains available as a secondary page for local clips. It
previews a clip in the browser and can automatically sample and analyze it.
The original video remains in the browser; when the user clicks **Analyze
video**, only resized JPEG still frames are sent to the backend. The backend
uses Gemini Flash when `GEMINI_API_KEY` is configured and falls back to local
YOLO when the key is absent or Gemini is rate-limited. The optional local
dependencies and model weights must be available for that fallback.

Set the Gemini key in the backend process environment; never put it in source
code or the frontend:

```bash
export GEMINI_API_KEY="your-key"
# Optional; defaults to gemini-2.5-flash
export GEMINI_MODEL="gemini-2.5-flash"
```

Without a key, install the optional vision dependencies to enable local YOLO:

```bash
cd BACKEND
python3 -m pip install -r requirements-vision.txt
```

The first local YOLO run may download model weights. Set `YOLO_MODEL` to use
different weights. If the optional dependencies or weights are missing, video
analysis returns an explicit error instead of silently reporting empty
detections.

Final zones are assigned only by polygon containment in `BACKEND/zones.json`;
the model's zone output is retained as a suggestion and never used as the final
zone. Add camera-specific polygon points as normalized `[x, y]` values in the
range 0–1. The supplied polygons are intentionally empty because no camera
layout was provided; until configured, detections have an unknown zone.

Automatic detection and the HLS live player are separate: live HLS playback
remains the primary page, and the live stream is not automatically analyzed.
The Video demo also retains manual frame annotation as a secondary option.

For a deployment behind a trusted reverse proxy, bind the service to the private
interface and terminate TLS at the proxy:

```bash
cd BACKEND
python3 -m drone_security --host 0.0.0.0 --port 8000 --database /var/lib/drone-security/drone_security.db
```

Create `/var/lib/drone-security` with write access for the service account before
starting it. Restrict port `8000` to the proxy; this built-in server is intended
for local/demo use and does not provide production-grade authentication.

## API

- `POST /api/frames` - ingest `{ts, frame_text, telemetry, frame_id?}`; duplicate supplied frame IDs are ignored
- `GET /api/frames?start=...&end=...&object=...&zone=...`
- `GET /api/events?start=...&end=...&object=...&zone=...`
- `GET /api/objects?type=vehicle&attrs={"colour":"blue"}&start=...&end=...`
- `GET /api/visits?entity=ent_...&date=2026-12-06`
- `GET /api/alerts?severity=high&start=...&end=...`
- `GET /api/entities`, `GET /api/telemetry`
- `GET /api/summary`
- `POST /api/video/analyze-frame` - analyze one resized JPEG still frame and index its detections
- `POST /api/video/summary` - summarize the indexed frames for one video upload
- `GET /api/video/summary?upload_id=...` - retrieve a persisted summary (omit `upload_id` for the latest)
- `POST /api/ask` - search indexed records for `{question}` and return supporting events; when the index is empty, the dashboard links to Video demo. Ask uses indexed descriptions and is not automatic visual recognition or a generative AI model.
- `GET /api/search?q=blue`

## Video-analysis feature and architecture

**Value:** turns an uploaded property clip into searchable, timestamped
security records without uploading the original video. Key requirements are
frame-linked detections/logs/alerts with grounded follow-up answers, conservative
vehicle attribute confidence, and zone assignment from configured polygons
only.

**Pipeline:** the browser samples frames at the selected interval and sends
them sequentially as JPEGs. Gemini Flash is tried when configured; a missing
key or exhausted rate limit selects local YOLO. Structured detections are
validated, make/model is retained only at confidence `>= 0.85`, colors only at
`>= 0.65`, and final zones are derived from detection-box centers and
`zones.json`. Per-frame analysis is cached by image SHA-256 and provider/model.
The existing SQLite index stores frames, detections, events, alerts, and video
summaries; the Ask endpoint answers from these indexed records.

**Prototype/testing:** `drone_security/vision.py` provides the Gemini REST
client, retry/backoff, local YOLO provider, frame validation, cache, summary,
and polygon assignment. The frame/text ingestion path remains available.
Run the backend regression suite with:

```bash
cd BACKEND
python3 -m unittest discover -v
```

## Python usage

```python
from drone_security.core import DroneSecurityService

service = DroneSecurityService("drone.db")
result = service.ingest_frame(
    "2026-12-06T22:01:00Z",
    "A blue Ford F150 remains in the garage",
    {"zone": "garage", "lat": 1.0, "lon": 1.0, "alt_m": 12, "battery_pct": 80},
)
print(result)
```
