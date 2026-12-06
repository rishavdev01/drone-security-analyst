const API = new URL("./api", document.baseURI).pathname;
const $ = (selector) => document.querySelector(selector);
const severityOrder = { critical: 0, high: 1, medium: 2, low: 3 };
const state = {
  summary: null,
  frames: [],
  events: [],
  alerts: [],
  entities: [],
  telemetry: [],
  currentPage: "live",
  simulatedTime: null,
  clockBase: null,
  clockStartedAt: Date.now(),
  clockSourceTimestamp: null,
  speed: 1,
  usingMock: false,
  initialized: false,
  loading: false,
  videoUrl: null,
  videoUploadId: null,
  videoFrameCounter: 0,
  videoAnalysisFrames: [],
  liveHls: null,
};

const escapeHtml = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);

const humanise = (value) =>
  String(value || "Unknown").replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());

const dateTime = (value) => {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : date.toISOString().replace("T", " ").replace(/\.\d{3}Z$/, "Z");
};

const timeOnly = (value) => {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
};

const number = (value, fraction = 0) =>
  Number.isFinite(Number(value)) ? Number(value).toLocaleString(undefined, { maximumFractionDigits: fraction }) : "—";

async function getJson(path) {
  const response = await fetch(`${API}${path}`, { headers: { Accept: "application/json" } });
  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const error = await response.json();
      message = error.error || message;
    } catch { /* The response may be non-JSON. */ }
    throw new Error(message);
  }
  return response.json();
}

async function loadMockData() {
  const response = await fetch("./mock.json");
  if (!response.ok) throw new Error("Dashboard API is unavailable and local sample data could not be loaded.");
  const mock = await response.json();
  return {
    summary: mock.summary,
    frames: mock.frames,
    events: mock.events,
    alerts: mock.alerts,
    entities: mock.entities,
    telemetry: mock.telemetry,
  };
}

async function loadData() {
  if (state.loading) return;
  state.loading = true;
  hideError();
  try {
    const [summary, frames, events, alerts, entities, telemetry] = await Promise.all([
      getJson("/summary"),
      getJson("/frames"),
      getJson("/events"),
      getJson("/alerts"),
      getJson("/entities"),
      getJson("/telemetry"),
    ]);
    Object.assign(state, { summary, frames, events, alerts, entities, telemetry, usingMock: false, initialized: true });
    $("#fallback-banner").hidden = true;
    setBackendStatus(true);
  } catch (error) {
    if (state.initialized) {
      setBackendStatus(false);
      showError(`${error.message} Could not sync; showing the last loaded records.`);
      return;
    }
    try {
      Object.assign(state, await loadMockData(), { usingMock: true, initialized: true });
      $("#fallback-banner").hidden = false;
      setBackendStatus(false);
      showError(`${error.message} Loaded local sample data instead.`);
    } catch (fallbackError) {
      setBackendStatus(false);
      showError(`${error.message} ${fallbackError.message}`);
      return;
    }
  } finally {
    state.loading = false;
  }
  renderAll();
}

function showError(message) {
  $("#error-message").textContent = message;
  $("#error-banner").hidden = false;
}

function hideError() {
  $("#error-banner").hidden = true;
}

function setBackendStatus(connected) {
  const status = $("#api-connection-status");
  status.classList.toggle("offline", !connected);
  $("#api-connection-label").textContent = connected ? "Backend connected" : "Backend offline";
  const siteIndicator = document.querySelector(".online-indicator");
  siteIndicator.classList.toggle("offline", !connected);
  siteIndicator.title = connected ? "Backend connected" : "Backend offline";
}

function switchPage(page) {
  state.currentPage = page;
  document.querySelectorAll(".page-panel").forEach((panel) => {
    panel.hidden = panel.id !== `page-${page}`;
  });
  document.querySelectorAll(".nav-item").forEach((item) => {
    item.classList.toggle("active", item.dataset.page === page);
  });
  const names = {
    live: ["Live footage", "Connect the primary HLS camera feed and monitor its connection."],
    overview: ["Property overview", "A grounded view of your property and drone activity."],
    events: ["Event log", "Search frame-linked activity across your property."],
    timeline: ["Frame timeline", "Inspect indexed frames and their supporting telemetry."],
    video: ["Video demo", "Analyze sampled frames, index results, and ask follow-up questions."],
    entities: ["Entity index", "Review persistent people and vehicle records."],
    agent: ["Ask the agent", "Ask a question and inspect the evidence behind the answer."],
  };
  $("#page-title").textContent = names[page][0];
  $("#page-subtitle").textContent = names[page][1];
  if (page === "events") renderEvents();
  if (page === "video" && state.initialized) loadSavedVideoAnalysis();
}

function renderAll() {
  state.events.sort((a, b) => new Date(b.ts) - new Date(a.ts));
  state.frames.sort((a, b) => new Date(b.ts) - new Date(a.ts));
  state.alerts.sort((a, b) => severityOrder[a.severity] - severityOrder[b.severity] || new Date(b.first_seen) - new Date(a.first_seen));
  renderSummary();
  renderAlerts();
  renderRecentFrames();
  renderEvents();
  renderTimeline();
  renderEntities();
  renderClock();
}

function renderSummary() {
  const summary = state.summary || {};
  const stats = summary.stats || {};
  const bySeverity = summary.alerts_by_severity || {};
  $("#stat-frames").textContent = number(stats.frames ?? state.frames.length);
  $("#stat-events").textContent = number(stats.events ?? state.events.length);
  $("#stat-alerts").textContent = number(stats.alerts ?? state.alerts.length);
  $("#stat-entities").textContent = number(stats.entities ?? state.entities.length);
  $("#stat-alerts-foot").textContent = `Critical ${number(bySeverity.critical ?? 0)} · High ${number(bySeverity.high ?? 0)} · Medium ${number(bySeverity.medium ?? 0)} · Low ${number(bySeverity.low ?? 0)}`;
  $("#event-nav-count").textContent = number(stats.events ?? state.events.length);
  $("#video-summary").textContent = summary.video_summary || "No indexed activity is available.";
  $("#video-summary-label").textContent = summary.video_summary_provider === "gemini"
    ? "GEMINI FLASH VIDEO SUMMARY"
    : "INDEXED ACTIVITY SUMMARY";
  $("#date-label").textContent = state.frames.length
    ? new Date(state.frames[0].ts).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric", year: "numeric" })
    : "No indexed date";
  renderDrone(summary.latest_telemetry || state.telemetry.at(-1), summary.latest_frame || state.frames[0]);
  $("#telemetry-point-count").textContent = `${number(state.telemetry.length)} data ${state.telemetry.length === 1 ? "point" : "points"}`;
  renderChart();
}

function renderDrone(telemetry, frame) {
  const connected = Boolean(telemetry);
  const battery = telemetry?.battery_pct;
  const altitude = telemetry?.alt_m;
  const zone = telemetry?.zone || frame?.detections?.[0]?.zone;
  const level = Number.isFinite(Number(battery)) ? Math.max(0, Math.min(100, Number(battery))) : 0;
  const status = connected ? "Telemetry received" : "No telemetry";
  $("#dock-status").textContent = status;
  $("#dock-status").className = `status-tag ${connected ? "online" : ""}`;
  $("#dock-drone-name").textContent = "Docked unit";
  $("#dock-battery").textContent = battery == null ? "Battery —" : `Battery ${number(battery)}%`;
  $("#dock-connectivity").textContent = connected ? "Telemetry received" : "No telemetry";
  $("#dock-meter-fill").style.width = `${level}%`;
  $("#dock-meter-fill").classList.toggle("low", level < 20 && battery != null);
  $("#drone-status-badge").textContent = connected ? status : "Awaiting telemetry";
  $("#drone-status-badge").className = `status-tag ${connected ? "online" : ""}`;
  $("#drone-name").textContent = "Docked unit";
  $("#drone-id").textContent = "Single-property drone";
  $("#drone-zone").textContent = zone ? humanise(zone) : "Waiting for latest frame";
  $("#drone-battery").textContent = battery == null ? "—" : `${number(battery)}%`;
  $("#drone-battery-fill").style.width = `${level}%`;
  $("#drone-battery-fill").classList.toggle("low", level < 20 && battery != null);
  $("#drone-altitude").textContent = altitude == null ? "—" : number(altitude, 1);
  $("#drone-connectivity").innerHTML = `<span class="connectivity-dot ${connected ? "connected" : ""}"></span>${connected ? "Received" : "—"}`;
  $("#drone-updated").textContent = telemetry ? dateTime(telemetry.ts) : "No telemetry yet";
}

function renderChart() {
  const node = $("#telemetry-chart");
  const points = state.telemetry.filter((row) => Number.isFinite(Number(row.alt_m)) || Number.isFinite(Number(row.battery_pct)));
  if (!points.length) {
    node.innerHTML = '<div class="chart-empty">Telemetry will appear when frames include flight data.</div>';
    return;
  }
  const width = 560;
  const height = 140;
  const left = 28;
  const right = width - 8;
  const top = 8;
  const bottom = height - 19;
  const innerWidth = right - left;
  const innerHeight = bottom - top;
  const values = (key) => points.map((point) => Number(point[key])).filter(Number.isFinite);
  const altitudeValues = values("alt_m");
  const altitudeMin = Math.min(0, ...altitudeValues);
  const altitudeMax = Math.max(1, ...altitudeValues);
  const project = (value, min, max) => bottom - ((value - min) / (max - min || 1)) * innerHeight;
  const path = (key, min, max) => points.map((point, index) => {
    const raw = Number(point[key]);
    if (!Number.isFinite(raw)) return null;
    const x = left + (points.length === 1 ? innerWidth / 2 : (index / (points.length - 1)) * innerWidth);
    return `${index === 0 || !points.slice(0, index).some((item) => Number.isFinite(Number(item[key]))) ? "M" : "L"}${x.toFixed(1)},${project(raw, min, max).toFixed(1)}`;
  }).filter(Boolean).join(" ");
  const altitudePath = path("alt_m", altitudeMin, altitudeMax);
  const batteryPath = path("battery_pct", 0, 100);
  const areaPath = altitudePath ? `${altitudePath} L${right},${bottom} L${left},${bottom} Z` : "";
  const ticks = [0, 1, 2, 3].map((index) => {
    const y = top + index * (innerHeight / 3);
    return `<line class="chart-grid" x1="${left}" y1="${y}" x2="${right}" y2="${y}"/><text class="chart-label" x="0" y="${y + 3}">${Math.round(altitudeMax - index * (altitudeMax - altitudeMin) / 3)}m</text>`;
  }).join("");
  const labels = points.length > 1
    ? `<text class="chart-label" x="${left}" y="${height - 2}">${escapeHtml(timeOnly(points[0].ts))}</text><text class="chart-label" text-anchor="end" x="${right}" y="${height - 2}">${escapeHtml(timeOnly(points.at(-1).ts))}</text>`
    : `<text class="chart-label" text-anchor="middle" x="${width / 2}" y="${height - 2}">${escapeHtml(timeOnly(points[0].ts))}</text>`;
  node.innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Altitude in meters and battery percentage over recorded time"><defs><linearGradient id="chartFill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#2875dd" stop-opacity=".16"/><stop offset="1" stop-color="#2875dd" stop-opacity="0"/></linearGradient></defs>${ticks}<path class="chart-fill-alt" d="${areaPath}"/><path class="chart-line-alt" d="${altitudePath}"/><path class="chart-line-battery" d="${batteryPath}"/>${labels}</svg>`;
}

function renderAlerts() {
  const alerts = state.alerts.slice(0, 5);
  $("#alert-count-chip").textContent = number(state.alerts.length);
  const container = $("#alerts-list");
  if (!alerts.length) {
    container.innerHTML = '<div class="empty-inline">No alerts in the indexed records.</div>';
    return;
  }
  container.innerHTML = alerts.map((alert) => {
    const evidence = parseEvidence(alert.evidence);
    const isReviewed = localStorage.getItem(`reviewed:${alert.alert_id}`) === "true";
    const currentEvidence = evidence.at(-1);
    return `<div class="alert-row"><span class="severity-marker ${escapeHtml(alert.severity)}"></span><div class="alert-copy"><div class="alert-topline"><span class="severity-label ${escapeHtml(alert.severity)}">${escapeHtml(alert.severity)}</span><span class="alert-rule">${escapeHtml(humanise(alert.rule))}</span></div><p class="alert-message">${escapeHtml(alert.message)}</p><div class="alert-action"><strong>Next:</strong> ${escapeHtml(alert.recommended_action || "Review evidence and verify activity.")}</div><button class="review-button ${isReviewed ? "reviewed" : ""}" data-review="${escapeHtml(alert.alert_id)}" aria-pressed="${isReviewed}">${isReviewed ? "✓ Reviewed" : "Mark reviewed"}</button>${currentEvidence ? ` <a class="frame-link" href="#frame-${escapeHtml(currentEvidence)}" data-open-frame="${escapeHtml(currentEvidence)}">Evidence ↗</a>` : ""}</div><span class="alert-time">${escapeHtml(dateTime(alert.first_seen))}</span></div>`;
  }).join("");
}

function parseEvidence(value) {
  if (Array.isArray(value)) return value;
  try { return JSON.parse(value || "[]"); } catch { return []; }
}

function renderRecentFrames() {
  const frames = state.frames.slice(0, 4);
  $("#recent-frames").innerHTML = frames.length
    ? frames.map((frame) => {
      const detection = frame.detections?.[0];
      return `<button class="frame-row frame-select" data-frame-id="${escapeHtml(frame.frame_id)}"><span class="frame-type-icon">${detection?.type === "vehicle" ? "⌑" : detection?.type === "person" ? "♙" : "▧"}</span><span class="frame-row-copy"><strong>${escapeHtml(frame.frame_text)}</strong><span>${escapeHtml(humanise(detection?.zone || frame.telemetry?.zone || "unknown zone"))}</span></span><span class="frame-time">${escapeHtml(timeOnly(frame.ts))}</span></button>`;
    }).join("")
    : '<div class="empty-inline">No frames have been indexed yet.</div>';
}

function renderEvents() {
  const search = ($("#event-search")?.value || "").trim().toLowerCase();
  const type = $("#event-type")?.value || "";
  const zone = $("#event-zone")?.value || "";
  const start = $("#event-start")?.value || "";
  const end = $("#event-end")?.value || "";
  const rows = state.events.filter((event) => {
    const frameText = state.frames.find((frame) => frame.frame_id === event.frame_id)?.frame_text || "";
    const text = `${event.object_text} ${event.log} ${frameText} ${event.entity_id} ${event.frame_id}`.toLowerCase();
    return (!search || text.includes(search))
      && (!type || event.object_type === type)
      && (!zone || event.zone === zone)
      && (!start || event.ts.slice(0, 10) >= start)
      && (!end || event.ts.slice(0, 10) <= end);
  });
  $("#events-loading").hidden = true;
  $("#events-empty").hidden = rows.length > 0;
  $("#events-table").innerHTML = rows.map((event) => {
    const frame = state.frames.find((item) => item.frame_id === event.frame_id);
    const detection = frame?.detections?.find((item) => item.entity_id === event.entity_id) || frame?.detections?.[0];
    const attrs = detection?.attrs ? Object.entries(detection.attrs).filter(([, value]) => value).map(([key, value]) => `${humanise(key)}: ${value}`).join(" · ") : "No attributes recorded";
    return `<tr><td>${escapeHtml(dateTime(event.ts))}</td><td class="object-cell">${escapeHtml(event.object_text)}</td><td>${escapeHtml(attrs || "No attributes recorded")}</td><td><span class="zone-chip">${escapeHtml(humanise(event.zone))}</span></td><td class="entity-id">${escapeHtml(event.entity_id || "—")}</td><td><a class="frame-link" href="#frame-${escapeHtml(event.frame_id)}" data-open-frame="${escapeHtml(event.frame_id)}">${escapeHtml(event.frame_id)} ↗</a></td></tr>`;
  }).join("");
}

function renderTimeline() {
  $("#timeline-count").textContent = `${number(state.frames.length)} indexed ${state.frames.length === 1 ? "frame" : "frames"}`;
  $("#timeline-empty").hidden = state.frames.length > 0;
  const ordered = [...state.frames].sort((a, b) => new Date(a.ts) - new Date(b.ts));
  $("#timeline-track").innerHTML = ordered.map((frame) => {
    const type = frame.detections?.[0]?.type || "object";
    return `<button class="timeline-marker ${escapeHtml(type)}" data-frame-id="${escapeHtml(frame.frame_id)}" title="${escapeHtml(`${dateTime(frame.ts)} — ${frame.frame_id}`)}" aria-label="Inspect frame ${escapeHtml(frame.frame_id)}"></button>`;
  }).join("");
}

function renderFrameInspector(frameId) {
  const frame = state.frames.find((item) => item.frame_id === frameId);
  if (!frame) return;
  document.querySelectorAll(".timeline-marker").forEach((marker) => {
    marker.classList.toggle("selected", marker.dataset.frameId === frameId);
  });
  const telemetry = frame.telemetry || {};
  const detections = (frame.detections || []).map((item) => {
    const attrs = item.attrs || {};
    const typeLabel = item.type === "vehicle"
      ? attrs.vehicle_class || "Vehicle"
      : humanise(item.type);
    const label = [
      attrs.colour,
      attrs.make_model,
      typeLabel,
    ].filter((value, index, list) => value && list.indexOf(value) === index).join(" ");
    const suggestion = item.zone_suggestion
      ? ` · model suggested ${humanise(item.zone_suggestion)}`
      : "";
    return `<span class="detection-chip">${escapeHtml(label)} · ${escapeHtml(humanise(item.zone || "unknown zone"))}${escapeHtml(suggestion)} · ${escapeHtml(Math.round((item.confidence || 0) * 100))}%${item.possible_match ? ` · Possible match: ${escapeHtml(item.possible_match)}` : ""}</span>`;
  }).join("") || "No detections recorded";
  $("#frame-inspector").innerHTML = `<div class="inspector-header"><div><h3>${escapeHtml(frame.frame_id)}</h3><p>${escapeHtml(dateTime(frame.ts))}</p></div><a class="frame-link" href="#page-timeline">Frame details</a></div><div class="inspector-grid"><div class="inspector-cell"><span>Frame description</span><strong>${escapeHtml(frame.frame_text)}</strong></div><div class="inspector-cell"><span>Detections</span><strong>${detections}</strong></div><div class="inspector-cell"><span>Telemetry</span><strong>${escapeHtml(telemetry.zone ? `${humanise(telemetry.zone)} · Alt ${telemetry.alt_m ?? "—"} m · Battery ${telemetry.battery_pct ?? "—"}%` : "No telemetry recorded")}</strong></div></div>`;
  $("#frame-inspector").scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function renderEntities() {
  $("#entities-empty").hidden = state.entities.length > 0;
  $("#entities-grid").innerHTML = state.entities.map((entity) => {
    const attrs = entity.attrs || {};
    const name = [attrs.colour, attrs.make_model, attrs.vehicle_class].filter(Boolean).join(" ") || humanise(entity.type);
    const visitsToday = Number(entity.visit_count || 0);
    return `<article class="card entity-card"><div class="entity-card-head"><span class="entity-avatar">${entity.type === "person" ? "♙" : "⌑"}</span><div><strong>${escapeHtml(name)}</strong><span>${escapeHtml(entity.type)} · ${escapeHtml(entity.entity_id)}</span></div></div><div class="entity-detail-grid"><div><span>First seen</span><strong>${escapeHtml(dateTime(entity.first_seen))}</strong></div><div><span>Last seen</span><strong>${escapeHtml(dateTime(entity.last_seen))}</strong></div><div><span>Recorded visits</span><strong>${number(visitsToday)} ${visitsToday === 1 ? "visit" : "visits"}</strong></div><div><span>Dwell time</span><strong>${escapeHtml(formatDuration(entity.dwell_seconds))}</strong></div></div></article>`;
  }).join("");
}

function formatDuration(seconds) {
  if (!Number.isFinite(Number(seconds))) return "—";
  const value = Math.max(0, Number(seconds));
  if (value < 60) return `${Math.floor(value)} sec`;
  const minutes = Math.floor(value / 60);
  return `${Math.floor(minutes / 60) ? `${Math.floor(minutes / 60)} hr ` : ""}${minutes % 60} min`;
}

async function askAgent(question) {
  $("#ask-error").hidden = true;
  $("#answer-area").innerHTML = '<div class="skeleton-list"><i></i><i></i></div>';
  try {
    let response;
    if (state.usingMock) {
      response = mockAnswer(question);
    } else {
      const result = await fetch(`${API}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ question }),
      });
      if (!result.ok) throw new Error((await result.json()).error || `Request failed (${result.status})`);
      response = await result.json();
    }
    renderAnswer(response);
  } catch (error) {
    $("#answer-area").innerHTML = "";
    $("#ask-error").textContent = `I couldn't query the index: ${error.message}`;
    $("#ask-error").hidden = false;
  }
}

function mockAnswer(question) {
  const words = question.toLowerCase().split(/\W+/).filter((word) => !["what", "were", "was", "the", "in", "on", "at", "show", "all", "any", "events", "video", "objects"].includes(word));
  const alertQuestion = /\b(alert|alerts|warning)\b/i.test(question);
  let matches = alertQuestion ? state.alerts.map((alert) => ({
    time: alert.first_seen, zone: alert.zone, object: alert.message,
    frame_id: parseEvidence(alert.evidence).at(-1), severity: alert.severity,
  })) : state.events.map((event) => ({
    time: event.ts, zone: event.zone, object: event.object_text, frame_id: event.frame_id,
  }));
  matches = matches.filter((row) => !words.length || words.some((word) => `${row.object} ${row.zone}`.toLowerCase().includes(word)));
  if (/after midnight/i.test(question)) matches = matches.filter((row) => Number(row.time?.slice(11, 13)) < 12);
  return {
    answer: matches.length
      ? `Found ${matches.length} matching indexed ${alertQuestion ? "alert" : "event"} record(s) in the local sample data.`
      : "I couldn't find supporting records for that question in the local sample data.",
    supporting_events: matches,
  };
}

function renderAnswer(result) {
  const rows = result.supporting_events || [];
  const nextStep = result.next_step;
  $("#answer-area").innerHTML = `<article class="answer-card"><div class="answer-heading">INDEXED RESPONSE</div><div class="answer-copy">${escapeHtml(result.answer || "No answer returned.")}</div>${rows.length ? `<div class="table-scroll"><table class="answer-table"><thead><tr><th>TIME</th><th>ZONE</th><th>OBJECT / ALERT</th><th>FRAME</th></tr></thead><tbody>${rows.map((row) => `<tr><td>${escapeHtml(dateTime(row.time || row.ts))}</td><td>${escapeHtml(humanise(row.zone))}</td><td>${escapeHtml(row.object || row.message || "—")}</td><td>${row.frame_id ? `<a class="frame-link" href="#frame-${escapeHtml(row.frame_id)}" data-open-frame="${escapeHtml(row.frame_id)}">${escapeHtml(row.frame_id)}</a>` : "—"}</td></tr>`).join("")}</tbody></table></div>` : ""}${nextStep ? `<div class="answer-copy"><button class="button button-outline" type="button" data-page-link="${escapeHtml(nextStep.page)}">${escapeHtml(nextStep.label)}</button></div>` : ""}</article>`;
}

function setLiveStreamStatus(label, tone = "") {
  const status = $("#live-stream-status");
  status.textContent = label;
  status.className = `status-tag${tone ? ` ${tone}` : ""}`;
}

function showLiveStreamError(message) {
  $("#live-stream-error").textContent = message;
  $("#live-stream-error").hidden = false;
}

function connectLiveStream() {
  const video = $("#live-stream");
  const source = $("#live-stream-url").value.trim();
  $("#live-stream-error").hidden = true;
  if (!source) {
    showLiveStreamError("Enter an HLS playlist URL to connect the live feed.");
    return;
  }

  let url;
  try {
    url = new URL(source);
  } catch {
    showLiveStreamError("Enter a valid HTTP(S) HLS playlist URL.");
    return;
  }
  if (!["http:", "https:"].includes(url.protocol)) {
    showLiveStreamError("Only HTTP(S) HLS stream URLs are supported.");
    return;
  }

  disconnectLiveStream();
  $("#live-stream-error").hidden = true;
  video.hidden = false;
  $("#live-video-empty").hidden = true;
  $("#live-disconnect").disabled = false;
  setLiveStreamStatus("Connecting", "warning");

  if (video.canPlayType("application/vnd.apple.mpegurl")) {
    video.src = url.href;
    video.load();
    return;
  }

  if (!window.Hls || !window.Hls.isSupported()) {
    video.hidden = true;
    $("#live-video-empty").hidden = false;
    $("#live-disconnect").disabled = true;
    setLiveStreamStatus("Unsupported", "warning");
    showLiveStreamError("This browser cannot play HLS. Use a browser with HLS.js support or native HLS playback.");
    return;
  }

  const hls = new window.Hls();
  state.liveHls = hls;
  hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
    video.play().catch(() => setLiveStreamStatus("Ready to play", "warning"));
  });
  hls.on(window.Hls.Events.ERROR, (_event, data) => {
    if (!data.fatal) return;
    hls.destroy();
    state.liveHls = null;
    showLiveStreamFailure("Could not load the HLS stream. Check the playlist URL and confirm the stream host permits browser access (CORS).");
  });
  hls.loadSource(url.href);
  hls.attachMedia(video);
}

function disconnectLiveStream() {
  const video = $("#live-stream");
  if (state.liveHls) {
    state.liveHls.destroy();
    state.liveHls = null;
  }
  video.pause();
  video.removeAttribute("src");
  video.load();
  video.hidden = true;
  $("#live-video-empty").hidden = false;
  $("#live-disconnect").disabled = true;
  $("#live-stream-error").hidden = true;
  setLiveStreamStatus("Not connected");
}

function showLiveStreamFailure(message) {
  const video = $("#live-stream");
  video.pause();
  video.hidden = true;
  $("#live-video-empty").hidden = false;
  $("#live-disconnect").disabled = false;
  setLiveStreamStatus("Stream unavailable", "warning");
  showLiveStreamError(message);
}

function handleLiveVideoError() {
  if (!$("#live-stream").currentSrc) return;
  if (state.liveHls) {
    state.liveHls.destroy();
    state.liveHls = null;
  }
  showLiveStreamFailure("Could not load the HLS stream. Check the playlist URL and browser access/CORS.");
}

function formatLocalInput(date) {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 16);
}

function formatVideoPosition(seconds) {
  const value = Math.max(0, Math.floor(seconds || 0));
  const hours = Math.floor(value / 3600);
  const minutes = Math.floor((value % 3600) / 60);
  const remainder = value % 60;
  return [hours, minutes, remainder].map((part) => String(part).padStart(2, "0")).join(":");
}

function newVideoUploadId() {
  return `upload_${globalThis.crypto?.randomUUID?.() || Date.now().toString(36)}`;
}

function handleVideoSelection(file) {
  if (!file) return;
  if (state.videoUrl) URL.revokeObjectURL(state.videoUrl);
  state.videoUrl = URL.createObjectURL(file);
  state.videoUploadId = newVideoUploadId();
  state.videoFrameCounter = 0;
  state.videoAnalysisFrames = [];
  const video = $("#video-preview");
  video.src = state.videoUrl;
  video.hidden = false;
  video.load();
  $("#video-upload-empty").hidden = true;
  $("#video-file-name").textContent = `${file.name} · ${(file.size / (1024 * 1024)).toFixed(1)} MB`;
  $("#video-file-name").hidden = false;
  $("#capture-video-time").disabled = false;
  $("#analyze-video-button").disabled = true;
  $("#video-position").textContent = "00:00:00";
  $("#frame-ingest-error").hidden = true;
  $("#frame-ingest-result").hidden = true;
  $("#analysis-error").hidden = true;
  $("#analysis-output").hidden = true;
  $("#analysis-progress-wrap").hidden = true;
}

function updateVideoPosition() {
  const video = $("#video-preview");
  if (!Number.isFinite(video.duration)) return;
  $("#video-position").textContent = `${formatVideoPosition(video.currentTime)} / ${formatVideoPosition(video.duration)}`;
}

function waitForVideoData(video) {
  if (video.readyState >= 2 && video.videoWidth > 0) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => {
      cleanup();
      reject(new Error("The browser could not decode a video frame."));
    }, 15000);
    const cleanup = () => {
      window.clearTimeout(timeout);
      video.removeEventListener("loadeddata", onLoaded);
      video.removeEventListener("error", onError);
    };
    const onLoaded = () => {
      cleanup();
      resolve();
    };
    const onError = () => {
      cleanup();
      reject(new Error("The selected video could not be decoded by this browser."));
    };
    video.addEventListener("loadeddata", onLoaded, { once: true });
    video.addEventListener("error", onError, { once: true });
  });
}

function seekVideo(video, seconds) {
  if (video.readyState >= 2 && Math.abs(video.currentTime - seconds) < 0.05) {
    return Promise.resolve();
  }
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => {
      cleanup();
      reject(new Error(`Could not seek to ${formatVideoPosition(seconds)}.`));
    }, 15000);
    const cleanup = () => {
      window.clearTimeout(timeout);
      video.removeEventListener("seeked", onSeeked);
      video.removeEventListener("error", onError);
    };
    const onSeeked = () => {
      cleanup();
      resolve();
    };
    const onError = () => {
      cleanup();
      reject(new Error("The selected video failed while seeking."));
    };
    video.addEventListener("seeked", onSeeked, { once: true });
    video.addEventListener("error", onError, { once: true });
    video.currentTime = seconds;
  });
}

function captureVideoFrame(video) {
  const maxWidth = 640;
  const scale = Math.min(1, maxWidth / video.videoWidth);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
  canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("The browser could not prepare a frame for analysis.");
  context.drawImage(video, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (!blob) {
        reject(new Error("The browser could not encode a sampled frame."));
        return;
      }
      const reader = new FileReader();
      reader.addEventListener("load", () => {
        if (typeof reader.result !== "string") {
          reject(new Error("Could not encode the sampled frame as an image."));
          return;
        }
        resolve(reader.result);
      });
      reader.addEventListener("error", () => reject(new Error("Could not read the sampled frame.")));
      reader.readAsDataURL(blob);
    }, "image/jpeg", 0.78);
  });
}

function renderVideoAnalysis(summary, frames) {
  const providers = new Set(frames.map((frame) => frame.provider));
  const providerLabels = [];
  if (providers.has("gemini")) providerLabels.push("Gemini Flash detections");
  if (providers.has("local_yolo")) providerLabels.push("local YOLO fallback");
  if (providers.has("indexed")) providerLabels.push("saved detections");
  providerLabels.push(summary.provider === "gemini" ? "Gemini summary" : "local evidence summary");
  const providerLabel = providerLabels.join(" · ");
  const frameRows = frames.map((frame) => {
    const detections = frame.detections?.length
      ? frame.detections.map((detection) => {
        const attrs = detection.attrs || {};
        const typeLabel = detection.type === "vehicle"
          ? attrs.vehicle_class || "Vehicle"
          : humanise(detection.type);
        const label = [
          attrs.colour,
          attrs.make_model,
          typeLabel,
        ].filter((value, index, list) => value && list.indexOf(value) === index).join(" ");
        const zone = detection.zone ? humanise(detection.zone) : "Zone unknown";
        const suggestion = detection.zone_suggestion
          ? ` · model suggested ${humanise(detection.zone_suggestion)}`
          : "";
        return `<span class="analysis-chip">${escapeHtml(label)} · ${escapeHtml(zone)}${escapeHtml(suggestion)} · ${escapeHtml(Math.round((detection.confidence || 0) * 100))}%</span>`;
      }).join("")
      : '<span class="analysis-chip muted-chip">No supported detections</span>';
    const alerts = frame.alerts?.length
      ? `<div class="analysis-alerts">${frame.alerts.map((alert) => `<span class="severity-label ${escapeHtml(alert.severity)}">${escapeHtml(alert.severity)}</span> ${escapeHtml(alert.message)}`).join("<br>")}</div>`
      : "";
    return `<details class="analysis-frame"><summary><span>${escapeHtml(dateTime(frame.ts))}</span><strong>${escapeHtml(frame.log || frame.description)}</strong></summary><div class="analysis-frame-body"><p>${escapeHtml(frame.description)}</p><div class="analysis-chips">${detections}</div>${alerts}<a class="frame-link" href="#frame-${escapeHtml(frame.frame_id)}" data-open-frame="${escapeHtml(frame.frame_id)}">Open indexed frame ↗</a></div></details>`;
  }).join("");
  $("#analysis-output").innerHTML = `<div class="analysis-summary"><span class="eyebrow">VIDEO SUMMARY · ${escapeHtml(providerLabel)}</span><p>${escapeHtml(summary.summary)}</p><span>${escapeHtml(number(summary.frame_count))} frames · ${escapeHtml(dateTime(summary.start_ts))} – ${escapeHtml(dateTime(summary.end_ts))}</span></div><div class="analysis-result-heading"><strong>Indexed frames, logs, and alerts</strong><span>${escapeHtml(number(frames.length))} sampled</span></div><div class="analysis-frame-list">${frameRows}</div><button class="text-button" type="button" data-page-link="agent">Ask follow-up questions about this video →</button>`;
  $("#analysis-output").hidden = false;
}

async function loadSavedVideoAnalysis() {
  const uploadId = localStorage.getItem("last-video-upload");
  if (state.videoUploadId || state.usingMock || !uploadId) return;
  try {
    const response = await fetch(`${API}/video/summary?upload_id=${encodeURIComponent(uploadId)}`, {
      headers: { Accept: "application/json" },
    });
    if (state.videoUploadId) return;
    if (response.status === 404) return;
    const summary = await response.json();
    if (!response.ok) throw new Error(summary.error || `Request failed (${response.status})`);
    if (state.videoUploadId) return;
    const prefix = `${summary.upload_id}_`;
    const savedFrames = state.frames
      .filter((frame) => frame.frame_id.startsWith(prefix))
      .sort((a, b) => new Date(a.ts) - new Date(b.ts));
    if (!savedFrames.length) return;
    const results = savedFrames.map((frame) => ({
      frame_id: frame.frame_id,
      ts: frame.ts,
      description: frame.frame_text,
      detections: frame.detections || [],
      alerts: state.alerts
        .filter((alert) => parseEvidence(alert.evidence).includes(frame.frame_id))
        .map((alert) => ({
          severity: alert.severity,
          rule: alert.rule,
          message: alert.message,
        })),
      log: state.events
        .filter((event) => event.frame_id === frame.frame_id)
        .map((event) => event.log)
        .join(" "),
      provider: "indexed",
    }));
    state.videoAnalysisFrames = results;
    renderVideoAnalysis(summary, results);
  } catch (error) {
    $("#analysis-error").textContent = `Could not restore the last video analysis: ${error.message}`;
    $("#analysis-error").hidden = false;
  }
}

async function analyzeSelectedVideo() {
  const button = $("#analyze-video-button");
  const video = $("#video-preview");
  const startValue = $("#video-start-time").value;
  const start = new Date(startValue);
  const interval = Number($("#analysis-interval").value);
  $("#analysis-error").hidden = true;
  $("#analysis-output").hidden = true;
  if (!state.videoUploadId || !video.videoWidth || !Number.isFinite(video.duration)) {
    $("#analysis-error").textContent = "Choose a browser-supported video before starting analysis.";
    $("#analysis-error").hidden = false;
    return;
  }
  if (!startValue || Number.isNaN(start.getTime())) {
    $("#analysis-error").textContent = "Set a valid video start time before analysis.";
    $("#analysis-error").hidden = false;
    return;
  }
  if (!Number.isInteger(interval) || interval < 1 || interval > 600) {
    $("#analysis-error").textContent = "Choose a sample interval from 1 to 600 seconds.";
    $("#analysis-error").hidden = false;
    return;
  }
  const sampleTimes = [];
  for (let time = 0; time < video.duration && sampleTimes.length < 120; time += interval) {
    sampleTimes.push(time);
  }
  if (!sampleTimes.length) {
    $("#analysis-error").textContent = "This video has no decodable duration.";
    $("#analysis-error").hidden = false;
    return;
  }
  if (sampleTimes.length === 120 && sampleTimes.at(-1) + interval < video.duration) {
    $("#analysis-error").textContent = "This interval would exceed 120 sampled frames. Increase it and try again.";
    $("#analysis-error").hidden = false;
    return;
  }

  if (state.videoAnalysisFrames.length) {
    state.videoUploadId = newVideoUploadId();
    state.videoFrameCounter = 0;
  }
  const previousTime = video.currentTime;
  const firstFrameNumber = state.videoFrameCounter + 1;
  const results = [];
  state.videoAnalysisFrames = [];
  button.disabled = true;
  $("#capture-video-time").disabled = true;
  $("#analysis-progress-wrap").hidden = false;
  $("#analysis-progress").max = sampleTimes.length;
  $("#analysis-progress").value = 0;
  try {
    video.pause();
    await waitForVideoData(video);
    for (let index = 0; index < sampleTimes.length; index += 1) {
      const seconds = sampleTimes[index];
      await seekVideo(video, seconds);
      const imageData = await captureVideoFrame(video);
      const timestamp = new Date(start.getTime() + seconds * 1000).toISOString();
      const frameNumber = firstFrameNumber + index;
      const frameId = `${state.videoUploadId}_${String(frameNumber).padStart(4, "0")}`;
      const response = await fetch(`${API}/video/analyze-frame`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({
          upload_id: state.videoUploadId,
          frame_id: frameId,
          ts: timestamp,
          image_data: imageData,
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || `Frame ${index + 1} failed (${response.status})`);
      results.push(result);
      state.videoAnalysisFrames = results;
      state.videoFrameCounter = frameNumber;
      $("#analysis-progress").value = index + 1;
      $("#analysis-progress-label").textContent = `Analyzed ${index + 1} of ${sampleTimes.length} sampled frames`;
    }

    const summaryResponse = await fetch(`${API}/video/summary`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ upload_id: state.videoUploadId }),
    });
    const summary = await summaryResponse.json();
    if (!summaryResponse.ok) throw new Error(summary.error || `Summary failed (${summaryResponse.status})`);
    localStorage.setItem("last-video-upload", state.videoUploadId);
    renderVideoAnalysis(summary, results);
    $("#analysis-progress-label").textContent = `Complete · ${sampleTimes.length} frames indexed`;
    await loadData();
  } catch (error) {
    $("#analysis-error").textContent = `Video analysis stopped after ${results.length} of ${sampleTimes.length} frames: ${error.message}`;
    $("#analysis-error").hidden = false;
    if (results.length) await loadData();
  } finally {
    if (Number.isFinite(previousTime) && Number.isFinite(video.duration)) {
      video.currentTime = Math.min(previousTime, Math.max(0, video.duration - 0.01));
    }
    button.disabled = false;
    $("#capture-video-time").disabled = !state.videoUploadId;
  }
}

function setFrameTimeFromVideo() {
  const startValue = $("#video-start-time").value;
  const start = new Date(startValue);
  const video = $("#video-preview");
  if (!startValue || Number.isNaN(start.getTime()) || !Number.isFinite(video.currentTime)) {
    $("#frame-ingest-error").textContent = "Set a video start time and select a video before capturing its timestamp.";
    $("#frame-ingest-error").hidden = false;
    return;
  }
  const frameTime = new Date(start.getTime() + video.currentTime * 1000);
  $("#frame-timestamp").value = formatLocalInput(frameTime);
  $("#video-position").textContent = `${formatVideoPosition(video.currentTime)} · ${dateTime(frameTime.toISOString())}`;
  $("#frame-ingest-error").hidden = true;
}

async function submitVideoFrame(event) {
  event.preventDefault();
  $("#frame-ingest-error").hidden = true;
  $("#frame-ingest-result").hidden = true;
  if (!state.videoUploadId) {
    $("#frame-ingest-error").textContent = "Choose a video before indexing a frame.";
    $("#frame-ingest-error").hidden = false;
    return;
  }
  const timestampValue = $("#frame-timestamp").value;
  const parsedTimestamp = new Date(timestampValue);
  if (!timestampValue || Number.isNaN(parsedTimestamp.getTime())) {
    $("#frame-ingest-error").textContent = "Set a valid timestamp for this video frame.";
    $("#frame-ingest-error").hidden = false;
    return;
  }

  const numericValue = (selector) => {
    const value = $(selector).value.trim();
    return value ? Number(value) : null;
  };
  const frameId = `${state.videoUploadId}_${String(state.videoFrameCounter + 1).padStart(4, "0")}`;
  const payload = {
    frame_id: frameId,
    ts: parsedTimestamp.toISOString(),
    frame_text: $("#frame-description").value.trim(),
    telemetry: {
      zone: $("#frame-zone").value,
      lat: numericValue("#frame-lat"),
      lon: numericValue("#frame-lon"),
      alt_m: numericValue("#frame-alt"),
      battery_pct: numericValue("#frame-battery"),
    },
  };
  const button = $("#ingest-frame-button");
  button.disabled = true;
  button.textContent = "Indexing…";
  try {
    const response = await fetch(`${API}/frames`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `Request failed (${response.status})`);
    state.videoFrameCounter += 1;
    $("#frame-ingest-result").innerHTML = `<strong>Frame indexed: ${escapeHtml(result.frame_id)}</strong><span>${escapeHtml(result.log)}</span>${result.alerts?.length ? `<span>${result.alerts.map((alert) => `${escapeHtml(alert.severity)} · ${escapeHtml(alert.rule)}: ${escapeHtml(alert.message)}`).join("<br>")}</span>` : ""}<button class="text-button" type="button" data-page-link="agent">Ask the agent about indexed activity →</button>`;
    $("#frame-ingest-result").hidden = false;
    await loadData();
  } catch (error) {
    $("#frame-ingest-error").textContent = `Could not index this frame: ${error.message}`;
    $("#frame-ingest-error").hidden = false;
  } finally {
    button.disabled = false;
    button.innerHTML = 'Index this frame <span>→</span>';
  }
}

function renderClock() {
  const newestTimestamp = state.frames[0]?.ts || state.telemetry.at(-1)?.ts || null;
  if (newestTimestamp && newestTimestamp !== state.clockSourceTimestamp) {
    state.clockSourceTimestamp = newestTimestamp;
    state.clockBase = new Date(newestTimestamp);
    state.simulatedTime = new Date(newestTimestamp);
    state.clockStartedAt = Date.now();
  }
  if (!state.simulatedTime) {
    const latest = state.frames[0]?.ts || state.telemetry.at(-1)?.ts;
    state.simulatedTime = latest ? new Date(latest) : new Date();
    state.clockBase = new Date(state.simulatedTime);
    state.clockStartedAt = Date.now();
  }
  const elapsed = Math.max(0, Date.now() - state.clockStartedAt) * state.speed;
  const clockValue = new Date(state.clockBase.getTime() + elapsed);
  $("#sim-clock").textContent = clockValue.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  $("#sim-clock").dateTime = clockValue.toISOString();
}

function bindEvents() {
  $("#main-nav").addEventListener("click", (event) => {
    const button = event.target.closest("[data-page]");
    if (button) switchPage(button.dataset.page);
  });
  $("#refresh-button").addEventListener("click", loadData);
  $("#retry-button").addEventListener("click", loadData);
  $("#live-stream-form").addEventListener("submit", (event) => {
    event.preventDefault();
    connectLiveStream();
  });
  $("#live-disconnect").addEventListener("click", disconnectLiveStream);
  $("#live-stream").addEventListener("loadedmetadata", () => setLiveStreamStatus("Ready to play", "warning"));
  $("#live-stream").addEventListener("playing", () => setLiveStreamStatus("Live", "online"));
  $("#live-stream").addEventListener("waiting", () => setLiveStreamStatus("Buffering", "warning"));
  $("#live-stream").addEventListener("error", handleLiveVideoError);
  $("#video-file").addEventListener("change", (event) => handleVideoSelection(event.target.files[0]));
  $("#video-preview").addEventListener("timeupdate", updateVideoPosition);
  $("#video-preview").addEventListener("loadedmetadata", () => {
    updateVideoPosition();
    $("#analyze-video-button").disabled = false;
  });
  $("#video-preview").addEventListener("error", () => {
    $("#analyze-video-button").disabled = true;
  });
  $("#analyze-video-button").addEventListener("click", analyzeSelectedVideo);
  $("#capture-video-time").addEventListener("click", setFrameTimeFromVideo);
  $("#frame-ingest-form").addEventListener("submit", submitVideoFrame);
  $("#event-search").addEventListener("input", renderEvents);
  ["event-type", "event-zone", "event-start", "event-end"].forEach((id) => $(`#${id}`).addEventListener("change", renderEvents));
  $("#timeline-track").addEventListener("click", (event) => {
    const marker = event.target.closest("[data-frame-id]");
    if (marker) renderFrameInspector(marker.dataset.frameId);
  });
  $("#recent-frames").addEventListener("click", (event) => {
    const marker = event.target.closest("[data-frame-id]");
    if (marker) {
      switchPage("timeline");
      renderFrameInspector(marker.dataset.frameId);
    }
  });
  document.body.addEventListener("click", (event) => {
    const pageLink = event.target.closest("[data-page-link]");
    if (pageLink) switchPage(pageLink.dataset.pageLink);
    const review = event.target.closest("[data-review]");
    if (review) {
      const key = `reviewed:${review.dataset.review}`;
      const isReviewed = localStorage.getItem(key) === "true";
      localStorage.setItem(key, String(!isReviewed));
      renderAlerts();
    }
    const evidence = event.target.closest("[data-open-frame]");
    if (evidence) {
      event.preventDefault();
      switchPage("timeline");
      renderFrameInspector(evidence.dataset.openFrame);
    }
  });
  $("#ask-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const input = $("#ask-input");
    const question = input.value.trim();
    if (question) askAgent(question);
  });
  document.querySelectorAll("[data-question]").forEach((button) => {
    button.addEventListener("click", () => {
      $("#ask-input").value = button.dataset.question;
      askAgent(button.dataset.question);
    });
  });
  $("#replay-speed").addEventListener("change", (event) => {
    const now = Date.now();
    state.clockBase = new Date(state.clockBase.getTime() + Math.max(0, now - state.clockStartedAt) * state.speed);
    state.clockStartedAt = now;
    state.speed = Number(event.target.value);
  });
}

bindEvents();
const initialDateTime = formatLocalInput(new Date());
$("#video-start-time").value = initialDateTime;
$("#frame-timestamp").value = initialDateTime;
loadData().then(loadSavedVideoAnalysis);
window.setInterval(renderClock, 1000);
window.setInterval(loadData, 15000);
window.addEventListener("beforeunload", () => {
  if (state.videoUrl) URL.revokeObjectURL(state.videoUrl);
});
