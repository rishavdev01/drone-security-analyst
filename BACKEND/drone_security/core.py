from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional


ZONES = {
    "main_gate",
    "garage",
    "driveway",
    "perimeter_fence",
    "front_door",
    "backyard",
    "dock",
}
COLOURS = {
    "black",
    "blue",
    "brown",
    "gray",
    "grey",
    "green",
    "orange",
    "red",
    "silver",
    "white",
    "yellow",
}
COOLDOWN_SECONDS = 30 * 60
DEFAULT_DATABASE_PATH = "/tmp/drone_security.db"


def parse_ts(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def normalise_text(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


class DroneSecurityStore:
    def __init__(
        self, database: str | Path = DEFAULT_DATABASE_PATH
    ) -> None:
        self.database = str(database)
        self.connection = sqlite3.connect(self.database, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self._create_tables()

    def close(self) -> None:
        self.connection.close()

    def _create_tables(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS frames (
                frame_id TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                frame_text TEXT NOT NULL,
                telemetry TEXT,
                summary_current INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS detections (
                detection_id TEXT PRIMARY KEY,
                frame_id TEXT NOT NULL,
                entity_id TEXT,
                type TEXT NOT NULL,
                attrs TEXT NOT NULL,
                zone TEXT,
                action TEXT,
                confidence REAL NOT NULL,
                possible_match TEXT,
                zone_suggestion TEXT,
                bbox TEXT,
                make_model_confidence REAL
            );
            CREATE TABLE IF NOT EXISTS entities (
                entity_id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                attrs TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                visit_count INTEGER NOT NULL DEFAULT 0,
                dwell_seconds REAL NOT NULL DEFAULT 0,
                last_zone TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
                event_id TEXT PRIMARY KEY,
                frame_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                zone TEXT,
                entity_id TEXT,
                object_type TEXT,
                object_text TEXT NOT NULL,
                log TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS alerts (
                alert_id TEXT PRIMARY KEY,
                severity TEXT NOT NULL,
                rule TEXT NOT NULL,
                entity_id TEXT,
                zone TEXT,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                duration_seconds REAL NOT NULL DEFAULT 0,
                message TEXT NOT NULL,
                evidence TEXT NOT NULL,
                recommended_action TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
            CREATE INDEX IF NOT EXISTS idx_events_entity ON events(entity_id);
            CREATE INDEX IF NOT EXISTS idx_alerts_rule_entity_zone
                ON alerts(rule, entity_id, zone);
            CREATE TABLE IF NOT EXISTS vision_cache (
                frame_hash TEXT NOT NULL,
                provider TEXT NOT NULL,
                model TEXT NOT NULL,
                response_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(frame_hash, provider, model)
            );
            CREATE TABLE IF NOT EXISTS video_summaries (
                upload_id TEXT PRIMARY KEY,
                summary TEXT NOT NULL,
                provider TEXT NOT NULL,
                frame_count INTEGER NOT NULL,
                start_ts TEXT NOT NULL,
                end_ts TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        detection_columns = {
            row["name"]
            for row in self.connection.execute("PRAGMA table_info(detections)")
        }
        for column, column_type in (
            ("zone_suggestion", "TEXT"),
            ("bbox", "TEXT"),
            ("make_model_confidence", "REAL"),
        ):
            if column not in detection_columns:
                self.connection.execute(
                    f"ALTER TABLE detections ADD COLUMN {column} {column_type}"
                )
        self.connection.commit()

    def frame_exists(self, frame_id: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM frames WHERE frame_id = ?", (frame_id,)
        ).fetchone()
        return row is not None

    def get_entity(self, entity_id: str) -> Optional[sqlite3.Row]:
        return self.connection.execute(
            "SELECT * FROM entities WHERE entity_id = ?", (entity_id,)
        ).fetchone()

    def insert_frame(
        self,
        frame_id: str,
        ts: str,
        frame_text: str,
        telemetry: Optional[dict],
    ) -> None:
        self.connection.execute(
            "INSERT INTO frames(frame_id, ts, frame_text, telemetry) VALUES (?, ?, ?, ?)",
            (frame_id, ts, frame_text, json.dumps(telemetry) if telemetry else None),
        )

    def insert_detection(
        self,
        frame_id: str,
        entity_id: Optional[str],
        detection: dict,
        possible_match: Optional[str],
    ) -> str:
        detection_id = "det_" + uuid.uuid4().hex
        self.connection.execute(
            """
            INSERT INTO detections
                (detection_id, frame_id, entity_id, type, attrs, zone, action, confidence,
                 possible_match, zone_suggestion, bbox, make_model_confidence)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                detection_id,
                frame_id,
                entity_id,
                detection["type"],
                json.dumps(detection["attrs"]),
                detection["zone"],
                detection["action"],
                detection["confidence"],
                possible_match,
                detection.get("zone_suggestion"),
                json.dumps(detection["bbox"]) if detection.get("bbox") is not None else None,
                detection.get("make_model_confidence"),
            ),
        )
        return detection_id

    def get_vision_cache(
        self, frame_hash: str, provider: str, model: str
    ) -> Optional[dict]:
        row = self.connection.execute(
            """
            SELECT response_json FROM vision_cache
            WHERE frame_hash = ? AND provider = ? AND model = ?
            """,
            (frame_hash, provider, model),
        ).fetchone()
        return json.loads(row["response_json"]) if row else None

    def put_vision_cache(
        self, frame_hash: str, provider: str, model: str, response: dict
    ) -> None:
        self.connection.execute(
            """
            INSERT OR REPLACE INTO vision_cache
                (frame_hash, provider, model, response_json, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                frame_hash,
                provider,
                model,
                json.dumps(response),
                utc_iso(datetime.now(timezone.utc)),
            ),
        )
        self.connection.commit()

    def save_video_summary(
        self,
        upload_id: str,
        summary: str,
        provider: str,
        frame_count: int,
        start_ts: str,
        end_ts: str,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO video_summaries
                (upload_id, summary, provider, frame_count, start_ts, end_ts, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(upload_id) DO UPDATE SET
                summary = excluded.summary,
                provider = excluded.provider,
                frame_count = excluded.frame_count,
                start_ts = excluded.start_ts,
                end_ts = excluded.end_ts,
                created_at = excluded.created_at
            """,
            (
                upload_id,
                summary,
                provider,
                frame_count,
                start_ts,
                end_ts,
                utc_iso(datetime.now(timezone.utc)),
            ),
        )
        self.connection.commit()

    def get_video_summary(self, upload_id: str) -> Optional[dict]:
        row = self.connection.execute(
            "SELECT * FROM video_summaries WHERE upload_id = ?", (upload_id,)
        ).fetchone()
        return dict(row) if row else None

    def insert_event(
        self,
        frame_id: str,
        ts: str,
        zone: Optional[str],
        entity_id: Optional[str],
        type_: str,
        object_text: str,
        log: str,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO events
                (event_id, frame_id, ts, zone, entity_id, object_type, object_text, log)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "evt_" + uuid.uuid4().hex,
                frame_id,
                ts,
                zone,
                entity_id,
                type_,
                object_text,
                log,
            ),
        )

    def upsert_entity(
        self,
        entity_id: str,
        type_: str,
        attrs: dict,
        ts: str,
        zone: Optional[str],
        elapsed_seconds: float,
        zone_changed: bool,
    ) -> dict:
        existing = self.get_entity(entity_id)
        if existing is None:
            visit_count = 1
            dwell_seconds = 0.0
            first_seen = ts
        else:
            current_attrs = json.loads(existing["attrs"])
            for key, value in attrs.items():
                if value is not None:
                    current_attrs[key] = value
            attrs = current_attrs
            visit_count = existing["visit_count"] + (1 if zone_changed else 0)
            dwell_seconds = existing["dwell_seconds"] + (
                elapsed_seconds if existing["last_zone"] == zone else 0.0
            )
            first_seen = existing["first_seen"]

        self.connection.execute(
            """
            INSERT INTO entities(entity_id, type, attrs, first_seen, last_seen, visit_count, dwell_seconds, last_zone)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(entity_id) DO UPDATE SET
                attrs = excluded.attrs,
                last_seen = excluded.last_seen,
                visit_count = excluded.visit_count,
                dwell_seconds = excluded.dwell_seconds,
                last_zone = excluded.last_zone
            """,
            (
                entity_id,
                type_,
                json.dumps(attrs),
                first_seen,
                ts,
                visit_count,
                dwell_seconds,
                zone,
            ),
        )
        return {
            "entity_id": entity_id,
            "type": type_,
            "attrs": attrs,
            "first_seen": first_seen,
            "last_seen": ts,
            "visit_count": visit_count,
            "dwell_seconds": dwell_seconds,
            "last_zone": zone,
        }

    def resolve_entity(
        self,
        detection: dict,
        ts: datetime,
    ) -> tuple[Optional[str], Optional[str], float]:
        attrs = detection["attrs"]
        unknown = not any(attrs.values()) and detection["type"] not in {"person", "object"}
        if unknown:
            return None, None, 0.0

        rows = self.connection.execute(
            "SELECT * FROM entities WHERE type = ?", (detection["type"],)
        ).fetchall()
        candidates: list[tuple[float, sqlite3.Row]] = []
        for row in rows:
            row_attrs = json.loads(row["attrs"])
            common = [
                key
                for key in ("colour", "make_model")
                if attrs.get(key) is not None and row_attrs.get(key) == attrs[key]
            ]
            known_match = len(common) > 0
            zone_match = row["last_zone"] == detection["zone"]
            try:
                elapsed = (ts - parse_ts(row["last_seen"])).total_seconds()
            except Exception:
                elapsed = float("inf")

            if known_match and zone_match and 0 <= elapsed <= 30 * 60:
                score = len(common) * 10 - elapsed / 60
                candidates.append((score, row))
            elif known_match and 0 <= elapsed <= 30 * 60:
                candidates.append((len(common) * 5 - elapsed / 60, row))

        if not candidates and detection["type"] == "person" and detection["zone"]:
            recent_people = []
            for row in rows:
                try:
                    elapsed = (ts - parse_ts(row["last_seen"])).total_seconds()
                except (TypeError, ValueError):
                    continue
                if (
                    row["last_zone"] == detection["zone"]
                    and 0 <= elapsed <= 30 * 60
                ):
                    recent_people.append((elapsed, row))
            if len(recent_people) == 1:
                person = recent_people[0][1]
                return person["entity_id"], None, 0.72
            if recent_people:
                recent_people.sort(key=lambda item: item[0])
                return None, recent_people[0][1]["entity_id"], 0.0

        if not candidates:
            return None, None, 0.0

        candidates.sort(key=lambda item: item[0], reverse=True)
        best = candidates[0][1]
        confidence = min(0.95, 0.65 + candidates[0][0] / 100)
        possible_match = None
        if len(candidates) > 1:
            possible_match = candidates[1][1]["entity_id"]
        return best["entity_id"], possible_match, confidence

    def commit_alert(
        self,
        severity: str,
        rule: str,
        entity_id: Optional[str],
        zone: Optional[str],
        ts: str,
        message: str,
        evidence: list[str],
        recommended_action: str,
        duration_seconds: float = 0.0,
    ) -> dict:
        now = parse_ts(ts)
        row = self.connection.execute(
            """
            SELECT * FROM alerts
            WHERE rule = ? AND entity_id IS ? AND zone IS ?
            ORDER BY last_seen DESC LIMIT 1
            """,
            (rule, entity_id, zone),
        ).fetchone()

        evidence_json = json.dumps(evidence)
        if row:
            first = parse_ts(row["first_seen"])
            last = parse_ts(row["last_seen"])
            if (now - last).total_seconds() <= COOLDOWN_SECONDS:
                duration = max(
                    row["duration_seconds"],
                    (now - first).total_seconds(),
                    duration_seconds,
                )
                combined_evidence = list(dict.fromkeys(json.loads(row["evidence"]) + evidence))
                self.connection.execute(
                    """
                    UPDATE alerts
                    SET severity = ?, last_seen = ?, duration_seconds = ?, message = ?,
                        evidence = ?, recommended_action = ?
                    WHERE alert_id = ?
                    """,
                    (
                        severity,
                        ts,
                        duration,
                        message,
                        json.dumps(combined_evidence),
                        recommended_action,
                        row["alert_id"],
                    ),
                )
                alert_id = row["alert_id"]
                evidence = combined_evidence
            else:
                alert_id = "alert_" + uuid.uuid4().hex
                duration = duration_seconds
                self.connection.execute(
                    """
                    INSERT INTO alerts
                        (alert_id, severity, rule, entity_id, zone, first_seen, last_seen,
                         duration_seconds, message, evidence, recommended_action)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alert_id,
                        severity,
                        rule,
                        entity_id,
                        zone,
                        ts,
                        ts,
                        duration,
                        message,
                        evidence_json,
                        recommended_action,
                    ),
                )
        else:
            alert_id = "alert_" + uuid.uuid4().hex
            duration = duration_seconds
            self.connection.execute(
                """
                INSERT INTO alerts
                    (alert_id, severity, rule, entity_id, zone, first_seen, last_seen,
                     duration_seconds, message, evidence, recommended_action)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    alert_id,
                    severity,
                    rule,
                    entity_id,
                    zone,
                    ts,
                    ts,
                    duration,
                    message,
                    evidence_json,
                    recommended_action,
                ),
            )

        return {
            "alert_id": alert_id,
            "severity": severity,
            "rule": rule,
            "entity": entity_id,
            "zone": zone,
            "message": message,
            "evidence": evidence,
            "recommended_action": recommended_action,
            "duration_seconds": duration,
        }

    def query_by_time(
        self,
        start: str,
        end: str,
        zone: Optional[str] = None,
    ) -> list[dict]:
        sql = "SELECT * FROM events WHERE ts >= ? AND ts <= ?"
        params: list[object] = [start, end]
        if zone:
            sql += " AND zone = ?"
            params.append(zone)
        sql += " ORDER BY ts"
        return [dict(row) for row in self.connection.execute(sql, params)]

    def query_by_object(
        self,
        type_: str,
        attrs: Optional[dict],
        start: Optional[str],
        end: Optional[str],
    ) -> list[dict]:
        sql = "SELECT * FROM events WHERE lower(object_type) = lower(?)"
        params: list[object] = [type_]
        if start:
            sql += " AND ts >= ?"
            params.append(start)
        if end:
            sql += " AND ts <= ?"
            params.append(end)
        sql += " ORDER BY ts"
        rows = [dict(row) for row in self.connection.execute(sql, params)]
        if attrs:
            needle = " ".join(str(value).lower() for value in attrs.values() if value)
            rows = [row for row in rows if needle in row["object_text"].lower()]
        return rows

    def count_visits(self, identifier: str, date: str) -> int:
        day = datetime.strptime(date[:10], "%Y-%m-%d")
        start = day.strftime("%Y-%m-%dT00:00:00")
        end = (day + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00")
        sql = "SELECT entity_id, zone FROM events WHERE ts >= ? AND ts < ?"
        params: list[object] = [start, end]
        if identifier.startswith("ent_"):
            sql += " AND entity_id = ?"
            params.append(identifier)
        else:
            sql += " AND lower(object_text) LIKE lower(?)"
            params.append("%" + identifier + "%")
        sql += " ORDER BY ts"
        rows = self.connection.execute(sql, params).fetchall()
        previous_zone: dict[Optional[str], Optional[str]] = {}
        visits: dict[Optional[str], int] = {}
        for row in rows:
            entity_id = row["entity_id"]
            zone = row["zone"]
            if entity_id not in previous_zone or previous_zone[entity_id] != zone:
                visits[entity_id] = visits.get(entity_id, 0) + 1
            previous_zone[entity_id] = zone
        return sum(visits.values())

    def list_alerts(
        self,
        severity: Optional[str],
        start: Optional[str],
        end: Optional[str],
    ) -> list[dict]:
        sql = "SELECT * FROM alerts WHERE 1 = 1"
        params: list[object] = []
        if severity:
            sql += " AND severity = ?"
            params.append(severity)
        if start:
            sql += " AND first_seen >= ?"
            params.append(start)
        if end:
            sql += " AND first_seen <= ?"
            params.append(end)
        sql += " ORDER BY first_seen"
        return [dict(row) for row in self.connection.execute(sql, params)]

    def search_frames_text(self, query: str) -> list[dict]:
        return [
            dict(row)
            for row in self.connection.execute(
                """
                SELECT * FROM frames
                WHERE lower(frame_text) LIKE lower(?) OR lower(frame_id) LIKE lower(?)
                ORDER BY ts
                """,
                ("%" + query + "%", "%" + query + "%"),
            )
        ]

    def list_frames(
        self,
        start: Optional[str] = None,
        end: Optional[str] = None,
        object_type: Optional[str] = None,
        zone: Optional[str] = None,
    ) -> list[dict]:
        sql = "SELECT * FROM frames WHERE 1 = 1"
        params: list[object] = []
        if start:
            sql += " AND ts >= ?"
            params.append(start)
        if end:
            sql += " AND ts <= ?"
            params.append(end)
        if zone:
            sql += """
                AND EXISTS (
                    SELECT 1 FROM detections d
                    WHERE d.frame_id = frames.frame_id AND d.zone = ?
                )
            """
            params.append(zone)
        if object_type:
            sql += """
                AND EXISTS (
                    SELECT 1 FROM detections d
                    WHERE d.frame_id = frames.frame_id AND lower(d.type) = lower(?)
                )
            """
            params.append(object_type)
        sql += " ORDER BY ts DESC"
        result = []
        for row in self.connection.execute(sql, params):
            frame = dict(row)
            frame["telemetry"] = json.loads(frame["telemetry"]) if frame["telemetry"] else None
            frame["detections"] = [
                {
                    **dict(detection),
                    "attrs": json.loads(detection["attrs"]),
                    "bbox": json.loads(detection["bbox"]) if detection["bbox"] else None,
                }
                for detection in self.connection.execute(
                    "SELECT * FROM detections WHERE frame_id = ?",
                    (frame["frame_id"],),
                )
            ]
            result.append(frame)
        return result

    def list_entities(self) -> list[dict]:
        entities = []
        for row in self.connection.execute(
            "SELECT * FROM entities ORDER BY last_seen DESC"
        ):
            entity = dict(row)
            entity["attrs"] = json.loads(entity["attrs"])
            entities.append(entity)
        return entities

    def list_telemetry(self, limit: int = 100) -> list[dict]:
        rows = self.connection.execute(
            "SELECT frame_id, ts, telemetry FROM frames WHERE telemetry IS NOT NULL ORDER BY ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
        result = []
        for row in reversed(rows):
            telemetry = json.loads(row["telemetry"])
            result.append(
                {
                    "frame_id": row["frame_id"],
                    "ts": row["ts"],
                    **telemetry,
                }
            )
        return result

    def event_evidence(
        self,
        entity_id: str,
        zone: Optional[str],
        limit: int = 10,
    ) -> list[str]:
        rows = self.connection.execute(
            """
            SELECT frame_id FROM events
            WHERE entity_id = ? AND zone IS ?
            ORDER BY ts DESC LIMIT ?
            """,
            (entity_id, zone, limit),
        ).fetchall()
        return [row["frame_id"] for row in reversed(rows)]

    def dashboard_summary(self) -> dict:
        counts = {
            "frames": self.connection.execute("SELECT COUNT(*) FROM frames").fetchone()[0],
            "events": self.connection.execute("SELECT COUNT(*) FROM events").fetchone()[0],
            "alerts": self.connection.execute("SELECT COUNT(*) FROM alerts").fetchone()[0],
            "entities": self.connection.execute("SELECT COUNT(*) FROM entities").fetchone()[0],
        }
        severity = {
            row["severity"]: row["count"]
            for row in self.connection.execute(
                "SELECT severity, COUNT(*) AS count FROM alerts GROUP BY severity"
            )
        }
        recent_frames = self.list_frames()
        telemetry = self.list_telemetry(limit=1)
        return {
            "stats": counts,
            "alerts_by_severity": {
                name: severity.get(name, 0)
                for name in ("critical", "high", "medium", "low")
            },
            "latest_frame": recent_frames[0] if recent_frames else None,
            "latest_telemetry": telemetry[-1] if telemetry else None,
        }

    def events_for_question(self, question: str) -> list[dict]:
        words = re.findall(r"[a-z0-9]+", question.lower())
        if any(word in {"alert", "alerts", "warning", "warnings"} for word in words):
            return self.list_alerts(None, None, None)

        rows = self.connection.execute(
            """
            SELECT e.*, f.frame_text
            FROM events e JOIN frames f ON f.frame_id = e.frame_id
            ORDER BY e.ts DESC
            """
        ).fetchall()
        stop_words = {
            "a", "an", "the", "what", "which", "who", "where", "when",
            "why", "how", "do", "does", "did", "is", "are", "was", "were",
            "have", "has", "had", "you", "i", "me", "we", "see", "seen",
            "saw", "show", "tell", "list", "all", "any", "events", "event",
            "happened", "occurred", "many", "count", "number", "times",
            "make", "made", "visit", "visits", "video", "footage", "clip", "objects",
            "object", "during", "after", "before", "to", "from", "in",
            "on", "at", "of", "for", "with", "and", "or", "there",
        }
        singular = {
            "trucks": "truck",
            "vehicles": "vehicle",
            "cars": "car",
            "people": "person",
            "persons": "person",
            "alerts": "alert",
            "warnings": "warning",
            "visits": "visit",
        }
        terms = [singular.get(word, word) for word in words if word not in stop_words]
        if not terms:
            return [dict(row) for row in rows]
        matched = []
        for row in rows:
            searchable = (
                f"{row['object_type']} {row['object_text']} "
                f"{row['frame_text']} {row['zone'] or ''}"
            ).lower()
            if all(term in searchable for term in terms):
                matched.append(dict(row))
        return matched

    def commit(self) -> None:
        self.connection.commit()


def extract_detections(frame_text: str, telemetry: Optional[dict]) -> list[dict]:
    text = frame_text.lower()
    detections: list[dict] = []
    zone = None
    for candidate in ZONES:
        if candidate.replace("_", " ") in text or candidate in text:
            zone = candidate
            break
    if zone is None and telemetry and telemetry.get("zone") in ZONES:
        zone = telemetry["zone"]

    if re.search(r"\b(person|man|woman|human|people)\b", text):
        detections.append(make_detection("person", {}, zone, frame_text))
    vehicle_match = re.search(
        r"\b(vehicle|car|truck|suv|van|motorcycle|bike|ford\s+[a-z0-9]+\b)",
        text,
    )
    if vehicle_match:
        attrs: dict[str, Optional[str]] = {"colour": None, "make_model": None}
        for colour in COLOURS:
            if re.search(r"\b" + re.escape(colour) + r"\b", text):
                attrs["colour"] = colour
                break
        makes = ("ford", "toyota", "honda", "tesla", "bmw", "chevrolet", "audi")
        for make in makes:
            if re.search(r"\b" + re.escape(make) + r"\b", text):
                attrs["make_model"] = make
                break
        model_match = re.search(r"\b(ford\s+(f150|ranger|explorer)|toyota\s+camry|honda\s+civic)\b", text)
        if model_match:
            attrs["make_model"] = model_match.group(1)
        detections.append(make_detection("vehicle", attrs, zone, frame_text))

    if not detections:
        detections.append(
            make_detection("object", {"colour": None, "make_model": None}, zone, frame_text)
        )
    return detections


def make_detection(
    type_: str,
    attrs: dict,
    zone: Optional[str],
    frame_text: str,
) -> dict:
    confidence = 0.8 if type_ in {"person", "vehicle"} else 0.4
    action = None
    if re.search(r"\b(moving|enter|leav|walk|drive|park|remain|loiter)\w*", frame_text.lower()):
        match = re.search(
            r"\b(moving|enter\w*|leav\w*|walk\w*|drive\w*|park\w*|remain\w*|loiter\w*)",
            frame_text.lower(),
        )
        action = match.group(1) if match else None
    return {
        "type": type_,
        "attrs": attrs,
        "zone": zone,
        "action": action,
        "confidence": confidence,
    }


def is_restricted_hour(ts: datetime) -> bool:
    hour = ts.hour
    return hour >= 21 or hour < 6


def validate_telemetry(telemetry: Optional[dict]) -> list[str]:
    if telemetry is None:
        return ["telemetry is missing"]

    def is_finite_number(value: object) -> bool:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        try:
            return math.isfinite(value)
        except OverflowError:
            return False

    errors = []
    if telemetry.get("zone") not in ZONES:
        errors.append("zone is missing or invalid")
    for field in ("lat", "lon", "alt_m", "battery_pct"):
        value = telemetry.get(field)
        if not is_finite_number(value):
            errors.append(f"{field} is missing or invalid")
    latitude = telemetry.get("lat")
    longitude = telemetry.get("lon")
    battery = telemetry.get("battery_pct")
    if isinstance(latitude, (int, float)) and not -90 <= latitude <= 90:
        errors.append("lat is outside its valid range")
    if isinstance(longitude, (int, float)) and not -180 <= longitude <= 180:
        errors.append("lon is outside its valid range")
    if isinstance(battery, (int, float)) and not 0 <= battery <= 100:
        errors.append("battery_pct is outside its valid range")
    return errors


class DroneSecurityService:
    def __init__(
        self, database: str | Path = DEFAULT_DATABASE_PATH
    ) -> None:
        self.store = DroneSecurityStore(database)

    def close(self) -> None:
        self.store.close()

    def ingest_frame(
        self,
        ts: str,
        frame_text: str,
        telemetry: Optional[dict],
        frame_id: Optional[str] = None,
        detections: Optional[list[dict]] = None,
    ) -> dict:
        if not ts or not isinstance(ts, str):
            raise ValueError("ts is required")
        if not frame_text or not isinstance(frame_text, str):
            raise ValueError("frame_text is required")
        try:
            parsed_ts = parse_ts(ts)
        except (TypeError, ValueError) as exc:
            raise ValueError("ts must be a parseable ISO timestamp") from exc

        canonical_ts = utc_iso(parsed_ts)
        if frame_id is not None and (not isinstance(frame_id, str) or not frame_id.strip()):
            raise ValueError("frame_id must be a non-empty string when provided")
        frame_id = frame_id or "frame_" + uuid.uuid4().hex[:12]
        existing_frame = self.store.connection.execute(
            "SELECT ts FROM frames WHERE frame_id = ?", (frame_id,)
        ).fetchone()
        if existing_frame:
            return {
                "frame_id": frame_id,
                "ts": existing_frame["ts"],
                "log": "Duplicate frame ignored; the indexed record was not changed.",
                "detections": [],
                "alerts": [],
                "duplicate": True,
            }
        if telemetry is not None and not isinstance(telemetry, dict):
            telemetry = None
        if detections is None:
            detections = extract_detections(frame_text, telemetry)
        elif not isinstance(detections, list):
            raise ValueError("detections must be a list")
        else:
            normalized_detections = []
            for item in detections:
                if not isinstance(item, dict) or item.get("type") not in {
                    "person",
                    "vehicle",
                    "object",
                }:
                    raise ValueError("each detection must have a supported type")
                attrs = item.get("attrs", {})
                if not isinstance(attrs, dict):
                    raise ValueError("detection attrs must be an object")
                zone = item.get("zone")
                if zone is not None and (
                    not isinstance(zone, str) or zone not in ZONES
                ):
                    raise ValueError("detection zone is invalid")
                confidence = item.get("confidence", 0.0)
                confidence_is_finite = False
                if isinstance(confidence, (int, float)) and not isinstance(
                    confidence, bool
                ):
                    try:
                        confidence_is_finite = math.isfinite(confidence)
                    except OverflowError:
                        confidence_is_finite = False
                if (
                    isinstance(confidence, bool)
                    or not isinstance(confidence, (int, float))
                    or not confidence_is_finite
                    or not 0 <= confidence <= 1
                ):
                    raise ValueError("detection confidence must be between 0 and 1")
                detection = make_detection(item["type"], attrs, zone, frame_text)
                detection["confidence"] = float(confidence)
                detection["action"] = item.get("action")
                detection["zone_suggestion"] = item.get("zone_suggestion")
                detection["bbox"] = item.get("bbox")
                detection["make_model_confidence"] = item.get("make_model_confidence")
                normalized_detections.append(detection)
            detections = normalized_detections

        evidence_alerts: list[dict] = []
        output_detections: list[dict] = []
        log_parts: list[str] = []

        for detection in detections:
            entity_id, possible_match, match_confidence = self.store.resolve_entity(
                detection, parsed_ts
            )
            if entity_id is None:
                entity_id = "ent_" + uuid.uuid4().hex[:12]

            confidence = max(detection["confidence"], match_confidence)
            existing = self.store.get_entity(entity_id)
            elapsed = 0.0
            zone_changed = True
            if existing:
                try:
                    elapsed = (parsed_ts - parse_ts(existing["last_seen"])).total_seconds()
                except Exception:
                    elapsed = 0.0
                zone_changed = existing["last_zone"] != detection["zone"]

            entity = self.store.upsert_entity(
                entity_id,
                detection["type"],
                detection["attrs"],
                canonical_ts,
                detection["zone"],
                max(0.0, elapsed),
                zone_changed,
            )
            self.store.insert_detection(
                frame_id,
                entity_id,
                detection,
                possible_match,
            )

            attrs = detection["attrs"]
            description = description_for(entity_id, detection["type"], attrs)
            zone = detection["zone"] or "unknown_zone"
            hhmm = parsed_ts.strftime("%H:%M")
            log = f"{description} spotted at {zone}, {hhmm}."
            log_parts.append(log)
            self.store.insert_event(
                frame_id,
                canonical_ts,
                detection["zone"],
                entity_id,
                detection["type"],
                description,
                log,
            )

            output_detections.append(
                {
                    "entity_id": entity_id,
                    "type": detection["type"],
                    "attrs": detection["attrs"],
                    "zone": detection["zone"],
                    "confidence": round(confidence, 2),
                    "zone_suggestion": detection.get("zone_suggestion"),
                    "bbox": detection.get("bbox"),
                    "make_model_confidence": detection.get("make_model_confidence"),
                    **({"possible_match": possible_match} if possible_match else {}),
                }
            )

            evidence_alerts.extend(
                self.evaluate_rules(
                    frame_id,
                    canonical_ts,
                    parsed_ts,
                    detection,
                    entity,
                    description,
                    possible_match,
                    telemetry,
                )
            )

        telemetry_errors = validate_telemetry(telemetry)
        if telemetry_errors:
            evidence_alerts.append(
                self.store.commit_alert(
                    "low",
                    "data_quality",
                    None,
                    telemetry.get("zone") if telemetry else None,
                    canonical_ts,
                    f"Telemetry validation failed at {canonical_ts}: {', '.join(telemetry_errors)}.",
                    [frame_id],
                    "Verify telemetry field values and restore the feed.",
                )
            )

        frames = []
        for detection in detections:
            frame_zone = detection["zone"]
            if telemetry and telemetry.get("zone") and telemetry.get("zone") != frame_zone:
                evidence_alerts.append(
                    self.store.commit_alert(
                        "low",
                        "telemetry_video_mismatch",
                        None,
                        frame_zone,
                        canonical_ts,
                        f"Telemetry zone {telemetry.get('zone')} differs from frame zone {frame_zone}; frame {frame_id}.",
                        [frame_id],
                        "Check telemetry and frame localisation.",
                    )
                )
                break

        self.store.insert_frame(frame_id, canonical_ts, frame_text, telemetry)
        self.store.commit()
        return {
            "frame_id": frame_id,
            "ts": canonical_ts,
            "log": " ".join(log_parts),
            "detections": output_detections,
            "alerts": evidence_alerts,
        }

    def evaluate_rules(
        self,
        frame_id: str,
        canonical_ts: str,
        parsed_ts: datetime,
        detection: dict,
        entity: dict,
        description: str,
        possible_match: Optional[str],
        telemetry: Optional[dict],
    ) -> list[dict]:
        alerts: list[dict] = []
        type_ = detection["type"]
        zone = detection["zone"]
        entity_id = entity["entity_id"]

        if type_ == "person" and zone:
            dwell = entity["dwell_seconds"]
            if dwell > 5 * 60:
                severity = "high" if is_restricted_hour(parsed_ts) else "medium"
                evidence = self.store.event_evidence(entity_id, zone)
                alerts.append(
                    self.store.commit_alert(
                        severity,
                        "loitering",
                        entity_id,
                        zone,
                        canonical_ts,
                        f"Person remained at {zone} for {int(dwell // 60)} min, based on frame {frame_id}.",
                        evidence or [frame_id],
                        "Review the live view and verify the person's continued presence.",
                        duration_seconds=dwell,
                    )
                )
            if zone == "dock":
                alerts.append(
                    self.store.commit_alert(
                        "critical",
                        "restricted_zone_entry",
                        entity_id,
                        zone,
                        canonical_ts,
                        f"Person entered the dock area at {canonical_ts}, based on frame {frame_id}.",
                        [frame_id],
                        "Require human approval before dispatching security; review the live view.",
                    )
                )

        if type_ in {"person", "vehicle"} and is_restricted_hour(parsed_ts):
            if type_ == "person" or not detection["attrs"].get("make_model"):
                alerts.append(
                    self.store.commit_alert(
                        "high",
                        "after_hours_presence",
                        entity_id,
                        zone,
                        canonical_ts,
                        f"{description} was present in {zone or 'an unknown zone'} during restricted hours at {parsed_ts.strftime('%H:%M')}; frame {frame_id}.",
                        [frame_id],
                        "Review the live view and verify whether the presence is authorised.",
                    )
                )

        if type_ == "vehicle":
            visits_today = self.store.count_visits(
                entity_id,
                parsed_ts.strftime("%Y-%m-%d"),
            )
            if visits_today > 2:
                severity = "medium" if visits_today > 3 else "low"
                alerts.append(
                    self.store.commit_alert(
                        severity,
                        "repeat_visit",
                        entity_id,
                        zone,
                        canonical_ts,
                        f"Vehicle {entity_id} has {visits_today} entries on {parsed_ts.strftime('%Y-%m-%d')}; frame {frame_id}.",
                        [frame_id],
                        "Review prior visits for this entity and verify whether the activity is authorised.",
                    )
                )

        if telemetry is not None:
            battery = telemetry.get("battery_pct")
            if isinstance(battery, (int, float)):
                if battery < 10:
                    severity = "high"
                elif battery < 20:
                    severity = "medium"
                else:
                    severity = None
                if severity:
                    alerts.append(
                        self.store.commit_alert(
                            severity,
                            "telemetry_anomaly",
                            None,
                            telemetry.get("zone"),
                            canonical_ts,
                            f"Drone battery is {battery}% at {canonical_ts}; frame {frame_id}.",
                            [frame_id],
                            "Return the drone to dock or replace the battery before continuing.",
                        )
                    )

        if possible_match:
            pass
        return alerts

    def get_summary(self, scope: str) -> str:
        if scope == "day":
            rows = self.store.connection.execute(
                "SELECT ts, log FROM events ORDER BY ts"
            ).fetchall()
            alerts = self.store.connection.execute(
                "SELECT severity, rule, first_seen, last_seen FROM alerts ORDER BY first_seen"
            ).fetchall()
        else:
            rows = self.store.connection.execute(
                "SELECT ts, log FROM events ORDER BY ts DESC LIMIT 100"
            ).fetchall()
            alerts = self.store.connection.execute(
                "SELECT severity, rule, first_seen, last_seen FROM alerts ORDER BY first_seen DESC LIMIT 20"
            ).fetchall()
        if not rows:
            return "No indexed activity is available."
        start = rows[0]["ts"]
        end = rows[-1]["ts"]
        objects = list(dict.fromkeys(row["log"].split(" spotted at ")[0] for row in rows))
        notable = ", ".join(
            f"{row['severity']} {row['rule']}" for row in alerts[:5]
        )
        notable_text = notable if notable else "no notable alerts"
        return (
            f"Between {start} and {end}, main objects were "
            f"{', '.join(objects[:5])}; notable alerts: {notable_text}."
        )


def description_for(entity_id: str, type_: str, attrs: dict) -> str:
    parts: list[str] = []
    if attrs.get("colour"):
        parts.append(attrs["colour"].capitalize())
    if attrs.get("make_model"):
        parts.append(attrs["make_model"].upper())
    if type_ == "person":
        return "Person"
    if type_ == "vehicle":
        vehicle_class = attrs.get("vehicle_class") or "vehicle"
        return " ".join([*parts, vehicle_class]) if parts else vehicle_class.capitalize()
    return "Object"
