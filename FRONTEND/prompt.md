# Role & Objective
You are a senior frontend engineer and product designer.
Build the dashboard for the "Drone Security Analyst Agent". It should look like part of the FlytBase product family: clean, modern, enterprise "Physical AI" console. It must be easy to read in a 5-8 minute screen-recorded demo.

# Context
- The backend (FastAPI) exposes:
  - GET /api/frames?start=&end=&object=&zone=
  - GET /api/events
  - GET /api/alerts?severity=
  - GET /api/entities
  - GET /api/telemetry
  - GET /api/summary
  - POST /api/ask {question}
- Alert example: "Person loitering at main gate, 00:01." Log example: "Blue Ford F150 spotted at garage, 12:00."
- Reference site: flytbase.com. Mirror its product-console feel: a Fleet Status card with online units and battery %, a live Altitude/Speed telemetry chart, health and connectivity tiles, a Recent Missions list, an Alerts card with severity and "time ago" stamps, and big stat counters (for example "4,210 missions today").

# Design System (verify against flytbase.com)
- Mood: light, airy, high-contrast, enterprise. Generous white space, rounded cards (12-16px radius), soft shadows, thin 1px borders.
- Palette tokens, defined as CSS variables:
  --bg: [white / very light grey]
  --surface: [white]
  --text: [near-black navy] --muted: [grey]
  --brand-green, --brand-blue, --brand-orange, --brand-pink: [sample from the logo mark]
  Use a brand-blue primary for buttons and links. Reserve red/orange/amber for severity: critical, high, medium, low.
- Typography: [sample the site's font; fall back to Inter]. Wordmark style: lowercase, bold first half and light second half, as in the logo. Numerals use tabular figures.
- Logo: a simple text/SVG wordmark, "flytbase-style", in the header. Do NOT copy or embed official FlytBase logos or assets. Use a neutral placeholder mark.
- Motion: subtle only (150-200ms fades, hover lifts, a pulsing "live" dot).
- Support light mode first. Dark mode is optional.

# Layout and Pages
1. Top bar: product name, site selector, "Live" indicator, clock showing the simulated time, and a replay speed control.
2. Overview (default):
   - Stat tiles: frames indexed, events logged, alerts by severity, unique entities.
   - Drone status card: ID, battery %, current zone, altitude, connectivity.
   - Live telemetry chart: altitude and battery over the simulated clock.
   - Alerts panel: severity chip, message, zone, time, "recommended action", and an acknowledge button.
   - One-sentence AI video summary banner.
3. Event Log: a table with time, object, attributes, zone, entity ID and frame link. Filters for object type, zone and time range. Text search.
4. Frame Index / Timeline: horizontal timeline with frame markers colored by event type. Click a frame to see its description, detections and telemetry. Show a site-map with zone highlights if time allows.
5. Entities: cards for each vehicle or person with first seen, last seen, visit count and dwell time ("Blue Ford F150: 2 visits today").
6. Ask the Agent: chat box with suggested questions ("What objects were in the video?", "Show all truck events", "Any alerts after midnight?"). Answers show a short text response and a table of supporting frames.

# Workflow
1. Scaffold with [React + Vite + Tailwind, or Streamlit with custom CSS]. Define the design tokens first.
2. Build shared components: Card, StatTile, SeverityChip, DataTable, Timeline, ChatPanel.
3. Wire pages to the API. Provide mock JSON fallbacks so the UI works if the API is down.
4. Self-check: contrast ratios (WCAG AA), no layout breaks at 1280px and 1440px widths, and every number on screen comes from the API.

# Boundaries
- NEVER copy FlytBase proprietary logos, images, text or code. Take inspiration from style only.
- NEVER hard-code demo numbers in components. Read everything from the API or mock files.
- Do not rely on color alone for severity. Add an icon or label.
- Do not add heavy libraries without need.

# Handling Uncertainty and Errors
- Show skeleton loaders while loading, a friendly empty state for no results, and an inline error with a retry button when a request fails.
- If a design choice is ambiguous, pick the simplest option, and note it in a DESIGN_NOTES.md.

# Output Format
- A runnable project with the file tree, then the code for each file.
- A short DESIGN_NOTES.md listing the tokens used and any assumptions.
- Finish with the exact commands to run and deploy it