from __future__ import annotations

import base64
import binascii
import json
import mimetypes
import re
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .core import DEFAULT_DATABASE_PATH, DroneSecurityService
from .vision import MAX_IMAGE_BYTES, VisionAnalyzer

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "FRONTEND"
UPLOAD_ID_PATTERN = re.compile(r"^upload_[A-Za-z0-9_-]{1,80}$")


class DroneSecurityAPI:
    def __init__(self, database: str | Path = DEFAULT_DATABASE_PATH) -> None:
        self.service = DroneSecurityService(database)
        self.vision = VisionAnalyzer(self.service.store)

    def close(self) -> None:
        self.service.close()

    def handle(self, method: str, path: str, body: dict | None = None):
        parsed = urlparse(path)
        query = parse_qs(parsed.query)
        route = parsed.path.removeprefix("/api")

        if method == "POST" and route == "/frames":
            if body is None:
                body = {}
            if not isinstance(body, dict):
                raise ValueError("request body must be an object")
            ts = body.get("ts")
            frame_text = body.get("frame_text")
            telemetry = body.get("telemetry")
            frame_id = body.get("frame_id")
            if not isinstance(ts, str):
                raise ValueError("ts is required")
            if not isinstance(frame_text, str):
                raise ValueError("frame_text is required")
            if telemetry is not None and not isinstance(telemetry, dict):
                telemetry = None
            if frame_id is not None and not isinstance(frame_id, str):
                raise ValueError("frame_id must be a string when provided")
            return self.service.ingest_frame(
                ts,
                frame_text,
                telemetry,
                frame_id,
            )
        if method == "POST" and route == "/video/analyze-frame":
            return self._analyze_video_frame(body)
        if method == "POST" and route == "/video/summary":
            return self._summarize_video(body)
        if method == "POST" and route == "/ask":
            question = (body or {}).get("question", "").strip()
            if not question:
                raise ValueError("question is required")
            return self._answer_question(question)
        if method == "GET" and route == "/frames":
            return self.service.store.list_frames(
                query.get("start", [None])[0],
                query.get("end", [None])[0],
                query.get("object", [None])[0],
                query.get("zone", [None])[0],
            )
        if method == "GET" and route == "/events":
            start = query.get("start", [None])[0]
            end = query.get("end", [None])[0]
            zone = query.get("zone", [None])[0]
            object_type = query.get("object", [None])[0]
            sql = "SELECT * FROM events WHERE 1 = 1"
            params = []
            if start:
                sql += " AND ts >= ?"
                params.append(start)
            if end:
                sql += " AND ts <= ?"
                params.append(end)
            if zone:
                sql += " AND zone = ?"
                params.append(zone)
            if object_type:
                sql += " AND lower(object_type) = lower(?)"
                params.append(object_type)
            sql += " ORDER BY ts DESC"
            return [
                dict(row)
                for row in self.service.store.connection.execute(sql, params)
            ]
        if method == "GET" and route == "/objects":
            attrs = json.loads(query["attrs"][0]) if query.get("attrs") else None
            return self.service.store.query_by_object(
                query.get("type", ["object"])[0],
                attrs,
                query.get("start", [None])[0],
                query.get("end", [None])[0],
            )
        if method == "GET" and route == "/visits":
            entity = query["entity"][0]
            date = query["date"][0]
            return {"count": self.service.store.count_visits(entity, date)}
        if method == "GET" and route == "/alerts":
            return self.service.store.list_alerts(
                query.get("severity", [None])[0],
                query.get("start", [None])[0],
                query.get("end", [None])[0],
            )
        if method == "GET" and route == "/entities":
            return self.service.store.list_entities()
        if method == "GET" and route == "/telemetry":
            return self.service.store.list_telemetry()
        if method == "GET" and route == "/summary":
            summary = self.service.store.dashboard_summary()
            saved_summary = self.service.store.connection.execute(
                "SELECT summary, provider FROM video_summaries ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
            summary["video_summary"] = (
                saved_summary["summary"]
                if saved_summary
                else self.service.get_summary("day")
            )
            summary["video_summary_provider"] = (
                saved_summary["provider"] if saved_summary else "indexed"
            )
            return summary
        if method == "GET" and route == "/search":
            return self.service.store.search_frames_text(query["q"][0])
        if method == "GET" and route == "/video/summary":
            if "upload_id" in query:
                upload_id = query["upload_id"][0]
                if not UPLOAD_ID_PATTERN.fullmatch(upload_id):
                    raise ValueError("upload_id is invalid")
                summary = self.service.store.get_video_summary(upload_id)
            else:
                row = self.service.store.connection.execute(
                    "SELECT * FROM video_summaries ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
                summary = dict(row) if row else None
            if summary is None:
                raise KeyError("404")
            return summary
        raise KeyError("404")

    def _analyze_video_frame(self, body: dict | None) -> dict:
        if not isinstance(body, dict):
            raise ValueError("request body must be an object")
        ts = body.get("ts")
        if not isinstance(ts, str):
            raise ValueError("ts is required")
        upload_id = body.get("upload_id")
        if not isinstance(upload_id, str) or not UPLOAD_ID_PATTERN.fullmatch(upload_id):
            raise ValueError("upload_id is invalid")
        frame_id = body.get("frame_id")
        if (
            not isinstance(frame_id, str)
            or not frame_id.startswith(upload_id + "_")
            or len(frame_id) > 160
        ):
            raise ValueError("frame_id must belong to this upload")
        image_data = body.get("image_data")
        if not isinstance(image_data, str):
            raise ValueError("image_data must be a JPEG data URL")
        match = re.fullmatch(r"data:image/jpeg;base64,([A-Za-z0-9+/=]+)", image_data)
        if not match or len(match.group(1)) > (MAX_IMAGE_BYTES * 4 // 3 + 8):
            raise ValueError("image_data must be a JPEG frame smaller than 2 MiB")
        try:
            image_bytes = base64.b64decode(match.group(1), validate=True)
        except binascii.Error as exc:
            raise ValueError("image_data contains invalid base64") from exc
        if not image_bytes or len(image_bytes) > MAX_IMAGE_BYTES:
            raise ValueError("image_data must be a JPEG frame smaller than 2 MiB")

        analysis = self.vision.analyze_image(image_bytes)
        detections = analysis["detections"]
        frame_text = analysis["description"].strip()
        if not frame_text:
            labels = [
                detection["attrs"].get("make_model")
                or detection["attrs"].get("vehicle_class")
                or detection["type"]
                for detection in detections
            ]
            frame_text = (
                f"Detected {', '.join(dict.fromkeys(labels))}."
                if labels
                else "No supported objects were detected."
            )
        result = self.service.ingest_frame(
            ts,
            frame_text,
            None,
            frame_id,
            detections,
        )
        return {
            **result,
            "provider": analysis["provider"],
            "model": analysis["model"],
            "frame_hash": analysis["frame_hash"],
            "description": frame_text,
        }

    def _summarize_video(self, body: dict | None) -> dict:
        if not isinstance(body, dict):
            raise ValueError("request body must be an object")
        upload_id = body.get("upload_id")
        if not isinstance(upload_id, str) or not UPLOAD_ID_PATTERN.fullmatch(upload_id):
            raise ValueError("upload_id is invalid")
        prefix = upload_id + "_"
        rows = self.service.store.connection.execute(
            """
            SELECT frame_id, ts, frame_text FROM frames
            WHERE substr(frame_id, 1, ?) = ?
            ORDER BY ts
            """,
            (len(prefix), prefix),
        ).fetchall()
        if not rows:
            raise ValueError("No indexed frames were found for this video upload")

        frame_ids = {row["frame_id"] for row in rows}
        alerts = self.service.store.list_alerts(None, None, None)
        alert_by_frame: dict[str, list[dict]] = {}
        for alert in alerts:
            evidence = alert["evidence"]
            if isinstance(evidence, str):
                evidence = json.loads(evidence)
            for frame_id in evidence:
                if frame_id in frame_ids:
                    alert_by_frame.setdefault(frame_id, []).append(
                        {
                            "severity": alert["severity"],
                            "rule": alert["rule"],
                            "message": alert["message"],
                        }
                    )

        frames = []
        for row in rows:
            detection_rows = self.service.store.connection.execute(
                """
                SELECT type, attrs, zone FROM detections
                WHERE frame_id = ?
                """,
                (row["frame_id"],),
            ).fetchall()
            detections = []
            for detection in detection_rows:
                detections.append(
                    {
                        "type": detection["type"],
                        "attrs": json.loads(detection["attrs"]),
                        "zone": detection["zone"],
                    }
                )
            frames.append(
                {
                    "frame_id": row["frame_id"],
                    "ts": row["ts"],
                    "description": row["frame_text"],
                    "detections": detections,
                    "alerts": alert_by_frame.get(row["frame_id"], []),
                }
            )

        summary, provider = self.vision.summarize(frames)
        self.service.store.save_video_summary(
            upload_id,
            summary,
            provider,
            len(frames),
            rows[0]["ts"],
            rows[-1]["ts"],
        )
        return {
            "upload_id": upload_id,
            "summary": summary,
            "provider": provider,
            "frame_count": len(frames),
            "start_ts": rows[0]["ts"],
            "end_ts": rows[-1]["ts"],
        }

    def _answer_question(self, question: str) -> dict:
        rows = self.service.store.events_for_question(question)
        words = set(re.findall(r"[a-z0-9]+", question.lower()))
        alert_question = bool(words & {"alert", "alerts", "warning", "warnings"})
        visit_question = bool(words & {"visit", "visits"})
        if alert_question:
            rows = [
                row
                for row in rows
                if not (
                    "after midnight" in question.lower()
                    and int(row["first_seen"][11:13]) >= 12
                )
            ]
            supporting = [
                {
                    "time": row["first_seen"],
                    "zone": row["zone"],
                    "object": row["message"],
                    "frame_id": (json.loads(row["evidence"]) or [None])[-1],
                    "rule": row["rule"],
                    "severity": row["severity"],
                }
                for row in rows
            ]
        else:
            supporting = [
                {
                    "time": row["ts"],
                    "zone": row["zone"],
                    "object": row["object_text"],
                    "frame_id": row["frame_id"],
                }
                for row in rows
            ]

        frame_count = self.service.store.connection.execute(
            "SELECT COUNT(*) FROM frames"
        ).fetchone()[0]
        if not frame_count:
            return {
                "answer": (
                    "No video frames are indexed yet. Upload a clip in Video demo, "
                    "describe and index at least one frame, then ask again."
                ),
                "supporting_events": [],
                "next_step": {"label": "Open Video demo", "page": "video"},
            }
        if not supporting:
            return {
                "answer": "No indexed records matched that question. Try another object, zone, or time range.",
                "supporting_events": [],
                "next_step": {"label": "Open event log", "page": "events"},
            }

        if visit_question and not alert_question:
            entity_days = {
                (row["entity_id"], row["ts"][:10])
                for row in rows
                if row["entity_id"]
            }
            visit_count = sum(
                self.service.store.count_visits(entity_id, date)
                for entity_id, date in entity_days
            )
            answer = (
                f"The index records {visit_count} visit(s) across "
                f"{len(entity_days)} matched entity-day(s)."
            )
            return {"answer": answer, "supporting_events": supporting}

        is_object_question = bool(words & {"object", "objects", "video", "footage"})
        if is_object_question and not alert_question:
            descriptions = list(dict.fromkeys(row["frame_text"] for row in rows))
            answer = f"The indexed frames describe: {', '.join(descriptions[:5])}."
        else:
            answer = (
                f"Found {len(supporting)} matching indexed "
                f"{'alert' if alert_question else 'event'} record(s)."
            )
        return {"answer": answer, "supporting_events": supporting}


def make_handler(api: DroneSecurityAPI):
    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, status: int, payload) -> None:
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > 5 * 1024 * 1024:
                    self._send_json(413, {"error": "request body exceeds 5 MiB"})
                    return
                body = json.loads(self.rfile.read(length) or b"{}")
                self._send_json(200, api.handle("POST", self.path, body))
            except (ValueError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def do_GET(self) -> None:
            if not urlparse(self.path).path.startswith("/api"):
                self._send_frontend_file()
                return
            try:
                self._send_json(200, api.handle("GET", self.path))
            except KeyError as exc:
                if exc.args == ("404",):
                    self._send_json(404, {"error": "not found"})
                else:
                    self._send_json(400, {"error": "missing query parameter"})
            except IndexError:
                self._send_json(400, {"error": "missing query parameter"})
            except json.JSONDecodeError as exc:
                self._send_json(400, {"error": f"invalid JSON query parameter: {exc}"})
            except ValueError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def _send_frontend_file(self) -> None:
            requested = urlparse(self.path).path.lstrip("/") or "index.html"
            target = (FRONTEND_DIR / requested).resolve()
            if not target.is_relative_to(FRONTEND_DIR.resolve()) or not target.is_file():
                self._send_json(404, {"error": "not found"})
                return
            content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args) -> None:
            return

    return Handler


def seed_demo_data_if_empty(service: DroneSecurityService) -> bool:
    frame_count = service.store.connection.execute(
        "SELECT COUNT(*) FROM frames"
    ).fetchone()[0]
    if frame_count:
        return False

    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    sample_frames = (
        (
            "demo-truck-garage-001",
            9,
            "Demo sample: A blue Ford F150 truck is parked in the garage.",
            "garage",
        ),
        (
            "demo-person-gate-001",
            6,
            "Demo sample: A person remains at the main gate.",
            "main_gate",
        ),
        (
            "demo-person-gate-002",
            0,
            "Demo sample: A person remains at the main gate.",
            "main_gate",
        ),
    )
    for frame_id, minutes_ago, frame_text, zone in sample_frames:
        timestamp = (now - timedelta(minutes=minutes_ago)).isoformat().replace(
            "+00:00", "Z"
        )
        service.ingest_frame(
            timestamp,
            frame_text,
            {
                "zone": zone,
                "lat": 0.0,
                "lon": 0.0,
                "alt_m": 10.0,
                "battery_pct": 80.0,
            },
            frame_id,
        )
    return True


def serve(
    host: str = "127.0.0.1",
    port: int = 8000,
    database: str | Path = DEFAULT_DATABASE_PATH,
) -> None:
    api = DroneSecurityAPI(database)
    try:
        if seed_demo_data_if_empty(api.service):
            print("Seeded three demo frames, including a garage vehicle and gate loitering.")
        server = ThreadingHTTPServer((host, port), make_handler(api))
        print(f"Drone security service listening on http://{host}:{port}")
        try:
            server.serve_forever()
        finally:
            server.server_close()
    finally:
        api.close()
