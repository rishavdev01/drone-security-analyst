# Drone Security Analyst

An AI security analyst for a docked drone that watches a fixed property. It turns sampled video frames and telemetry into structured detections, keeps a record of the people and vehicles it has seen, raises rule-based alerts with a suggested next step, and stores everything in a queryable index. A web dashboard and an "Ask the agent" page let you review events and ask follow-up questions, with the evidence (frame ID and timestamp) shown for every answer.

Built for the FlytBase Agentic AI Engineer assignment.

| | |
|---|---|
| **Live demo** | https://drone-security-analyst-tpn1.onrender.com/ |
| **Video walkthrough** | https://youtu.be/bwJLlPP2SMs |
| **Report** | See the submitted report PDF (design, testing, results, AI tool usage) |

> The demo runs on a free Render instance. If it has been idle, the first load can take up to a minute while the service wakes up. The database resets on restart; three demo frames (including a person at the main gate and a blue truck in the garage) are added automatically when the database has no frames.

## Screenshots

![Overview dashboard](docs/screenshots/overview.jpg)
*Overview: frames indexed, events, alerts, entities, drone status and telemetry.*

![Ask the agent: open question](docs/screenshots/ask-objects.jpg)
*Ask the agent: "What objects were in the video?" with the supporting records.*

![Ask the agent: object query](docs/screenshots/ask-truck.jpg)
*Ask the agent: "Show all truck events" returns the matching record and its frame ID.*

## Features

- **Video demo:** upload a local video, choose the start time and the sampling interval, and click **Analyze**. Frames are sampled in the browser; only still images and their descriptions are sent to the backend, and the video stays on your device.
- **Frame descriptions:** Gemini Flash is used when `GEMINI_API_KEY` is set; otherwise, or when Gemini is rate-limited, the app falls back to local YOLO11n (Ultralytics, CPU), which needs no key. The public demo screenshots show the YOLO fallback.
- **Event log, frame timeline and entities:** every detection is stored with time, zone, object type and source frame.
- **Rule-based alerts:** each alert has a severity, a context sentence and a suggested next step, and can be marked as reviewed.
- **Ask the agent:** questions by object, time or in plain words, answered from the stored records with a table of supporting evidence. It does not identify people or infer intent.
- **Telemetry and data quality:** battery, altitude and data link are shown, and frames with missing telemetry raise a low-severity data-quality alert.
- **Manual annotation:** add a verified description for a moment ("Index a moment manually").
- **Live footage page:** plays a browser-accessible HLS playlist that you enter in the page. The URL is used only by the browser and is not stored by the backend, the HLS host must allow browser access (CORS), and live streams are not analysed automatically.

## How it works

```mermaid
flowchart LR
  A[Video upload in browser] --> B[Frame sampler]
  B --> C[Analyze API: still frames]
  C --> D[Gemini Flash, or local YOLO11n fallback]
  D --> E[Entity tracker]
  E --> F[Rule engine: alerts and next step]
  F --> G[(SQLite index)]
  T[Telemetry and zones.json] --> F
  T --> G
  G --> H[Dashboard]
  G --> I[Ask the agent]
```

### Alert rules

| Rule | Trigger | Severity | Status |
|---|---|---|---|
| `loitering` | Person stays in the same zone beyond the loitering limit (assumed 5 min) | medium; high after hours | Shown in demo |
| `data_quality` | Frame has missing or inconsistent telemetry | low | Shown in demo |
| `after_hours_presence` | Person or unknown vehicle between 22:00 and 05:00 | high | Designed |
| `repeat_visit` | Same vehicle enters more than 2 times a day | low to medium | Designed |
| `restricted_zone_entry` | Person in the dock area | critical | Designed |
| `telemetry_anomaly` | Battery below 20 percent, or altitude / geofence breach | medium to high | Designed |

Thresholds are assumptions and can be tuned.

## Tech stack

- **Backend:** Python, standard-library HTTP server, SQLite
- **Vision:** Gemini Flash (optional, via API key) with Ultralytics YOLO11n as the local CPU fallback
- **Frontend:** plain HTML and JavaScript served by the backend (hls.js is vendored in `FRONTEND/vendor`)
- **Deployment:** Docker, hosted on Render

## Project structure

```
.
├── BACKEND/
│   ├── drone_security/        # server, API, rules, vision, database code
│   ├── zones.json             # named zones (for example main_gate, garage)
│   ├── yolo11n.pt             # YOLO11n weights (bundled so no download is needed)
│   ├── requirements-vision.txt
│   ├── test_drone_security.py
│   ├── test_dashboard_api.py
│   └── test_vision.py
├── FRONTEND/
│   ├── index.html
│   ├── app.js
│   ├── styles.css
│   ├── mock.json
│   ├── vendor/hls.min.js
│   └── DESIGN_NOTES.md
├── Dockerfile
├── .dockerignore
├── .gitignore
└── README.md
```

## Run locally

Requirements: Python 3.12 is recommended (PyTorch wheels can lag behind the newest Python versions).

```bash
git clone https://github.com/rishavdev01/drone-security-analyst.git
cd drone-security-analyst/BACKEND

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-vision.txt

python -m drone_security --host 127.0.0.1 --port 8123 --database /tmp/drone_security.db
```

Open http://127.0.0.1:8123. The backend serves the dashboard and the API on the same port. On first start, three demo frames are added only if the database has no frames; existing records are left unchanged.

**Optional: Gemini descriptions.** Set the key in the backend's environment, never in source code or the frontend:

```bash
export GEMINI_API_KEY="your-key"
```

Without a key, or when Gemini is rate-limited, the app uses the local YOLO11n fallback.

If `yolo11n.pt` is missing, Ultralytics tries to download it on first use. If that download is blocked on your network, place the file in `BACKEND/` manually.

## Run with Docker

```bash
docker build -t drone-security .
docker run --rm -p 7860:7860 drone-security
```

Open http://localhost:7860. The container stores its database in `/tmp`, so data is reset whenever it restarts and the sample data is created again.

## Deploy on Render

1. Push the repository to GitHub.
2. In Render, create a **Web Service** from the repo and choose the **Docker** environment.
3. Set the environment variable `PORT` to `7860` so traffic reaches the server.
4. Deploy. The first build takes several minutes because of PyTorch.

Free instances have limited memory and sleep when idle. Use short clips for the Analyze step.

## Try it

1. Open **Video demo**, click **Browse video**, pick a short clip, set the sampling interval and click **Analyze**.
2. Check **Overview**, **Event log**, **Frame timeline** and **Entities** for the new detections and alerts.
3. Open **Ask the agent** and try:
   - "What objects were in the video?"
   - "Show all truck events"
   - "Any alerts after midnight?"
4. Open an alert and use **Evidence** to jump to the frame behind it.

## Testing

```bash
cd BACKEND
python3 -m unittest discover
```

The suite has 28 backend tests covering the core logic, the dashboard API and the vision module.

## Assumptions and limitations

- The camera is fixed at the dock, so zones are defined once in `zones.json`.
- In YOLO fallback mode the app reports standard COCO classes (car, person, bus, and so on) and cannot read make or model; "Ford F150" in the demo comes from the seeded sample record. Gemini descriptions are richer but need a key and quota.
- Detections from uploaded clips can appear in the "Unknown" zone, because automatic zone mapping for uploads is not finished.
- Entity matching across frames is basic, so one real object can appear as several entities.
- Timestamps are stored in UTC.
- Live streams are played but not analysed.

## Next steps

- Match entities across frames with a tracker or appearance embeddings.
- Assign zones to uploaded detections automatically from the zone polygons.
- Compare Gemini captions with the YOLO fallback on labelled frames, add a confidence gate for make and model, and use the cloud model only on alert-triggering frames.
- Analyse live HLS or RTSP streams, and connect a real dock telemetry feed.
- Build a labelled evaluation set to measure alert precision and recall.
- Persistent database, authentication, notifications and an alert-acknowledgement workflow.

## AI tool usage

GitHub Copilot (agent mode) implemented the automatic video analysis and the single-port serving; Claude helped with setup, debugging and deployment, and with the report. See the report for details.

## License and credits

Ultralytics YOLO is licensed under AGPL-3.0, so check its terms before running this as a public service beyond a demo. Dashboard styling is inspired by FlytBase's console.
