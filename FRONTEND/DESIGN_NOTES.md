# Design notes

- Uses a light, airy console layout with a small custom wordmark; no FlytBase-owned logos or other assets are included.
- Tokens in `styles.css` use navy text, pale neutral surfaces, blue primary actions, green connectivity accents, and labelled severity badges.
- The frontend uses static HTML, CSS and JavaScript with hls.js for browser HLS playback. The backend serves it and `/api` from the same origin.
- The primary Live footage page plays an HLS playlist directly in the browser using hls.js where native HLS playback is unavailable. No camera URL is preconfigured; the stream host must allow browser access (CORS), and the URL is not persisted or sent to the backend.
- The secondary Video demo previews a user-selected clip locally and lets the user index factual frame descriptions; no video file is uploaded and no visual-recognition model is available.
- Live dashboard values are read from the SQLite-backed API. If it is unavailable, the UI loads `mock.json`, displays a sample-mode banner, and keeps those fixture values visibly distinct from live data.
- Alert review state is kept in this browser's local storage and does not change or delete the append-only alert record.
- Live footage playback is separate from backend frame ingestion: the service still stores text frame descriptions and telemetry, not video, and it has no preconfigured physical drone connection. The dashboard identifies these limits instead of implying automatic video analysis.
- Property geofence coordinates and altitude limits were not supplied, so the backend flags malformed telemetry but does not invent geofence or altitude-breach thresholds.
