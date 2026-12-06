import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.request import urlopen

from drone_security.api import (
    DroneSecurityAPI,
    make_handler,
    seed_demo_data_if_empty,
)


class DashboardApiTests(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        os.unlink(self.path)
        self.api = DroneSecurityAPI(self.path)

    def tearDown(self):
        self.api.close()
        os.unlink(self.path)

    def test_dashboard_endpoints_return_ingested_records(self):
        self.api.handle(
            "POST",
            "/api/frames",
            {
                "ts": "2026-12-06T22:10:00Z",
                "frame_text": "A blue Ford F150 truck is parked in the garage",
                "telemetry": {
                    "zone": "garage",
                    "lat": 1,
                    "lon": 1,
                    "alt_m": 12,
                    "battery_pct": 72,
                },
            },
        )

        summary = self.api.handle("GET", "/api/summary")
        frames = self.api.handle("GET", "/api/frames")
        events = self.api.handle("GET", "/api/events")
        entities = self.api.handle("GET", "/api/entities")
        telemetry = self.api.handle("GET", "/api/telemetry")
        visits = self.api.handle(
            "GET",
            f"/api/visits?entity={entities[0]['entity_id']}&date=2026-12-06",
        )

        self.assertEqual(summary["stats"]["frames"], 1)
        self.assertEqual(frames[0]["detections"][0]["type"], "vehicle")
        self.assertEqual(events[0]["zone"], "garage")
        self.assertEqual(entities[0]["attrs"]["colour"], "blue")
        self.assertEqual(telemetry[0]["battery_pct"], 72)
        self.assertEqual(visits["count"], 1)

    def test_ask_returns_evidence_from_index(self):
        result = self.api.handle(
            "POST",
            "/api/frames",
            {
                "ts": "2026-12-06T12:00:00Z",
                "frame_text": "A blue Ford F150 truck is parked in the garage",
                "telemetry": {
                    "zone": "garage",
                    "lat": 1,
                    "lon": 1,
                    "alt_m": 12,
                    "battery_pct": 72,
                },
            },
        )

        answer = self.api.handle(
            "POST", "/api/ask", {"question": "Show all truck events"}
        )
        self.assertEqual(answer["supporting_events"][0]["frame_id"], result["frame_id"])
        self.assertIn("1 matching indexed event", answer["answer"])

    def test_ask_handles_natural_language_object_question(self):
        self.api.handle(
            "POST",
            "/api/frames",
            {
                "ts": "2026-12-06T12:00:00Z",
                "frame_text": "A blue Ford F150 truck is parked in the garage",
                "telemetry": {"zone": "garage"},
            },
        )

        answer = self.api.handle(
            "POST",
            "/api/ask",
            {"question": "What objects did you see in the video?"},
        )

        self.assertIn(
            "A blue Ford F150 truck is parked in the garage", answer["answer"]
        )
        self.assertEqual(len(answer["supporting_events"]), 1)

    def test_ask_empty_index_suggests_video_demo(self):
        answer = self.api.handle(
            "POST", "/api/ask", {"question": "What objects were in the video?"}
        )

        self.assertIn("No video frames are indexed yet", answer["answer"])
        self.assertEqual(answer["next_step"]["page"], "video")

    def test_ask_counts_recorded_visits_for_matching_entity(self):
        telemetry = {"lat": 1, "lon": 1, "alt_m": 12, "battery_pct": 72}
        for timestamp, zone in (
            ("2026-12-06T09:00:00Z", "garage"),
            ("2026-12-06T09:05:00Z", "driveway"),
            ("2026-12-06T09:10:00Z", "garage"),
        ):
            self.api.handle(
                "POST",
                "/api/frames",
                {
                    "ts": timestamp,
                    "frame_text": f"A blue Ford F150 truck is at the {zone}",
                    "telemetry": {**telemetry, "zone": zone},
                },
            )

        answer = self.api.handle(
            "POST",
            "/api/ask",
            {"question": "How many visits did the blue Ford make?"},
        )

        self.assertIn("records 3 visit(s)", answer["answer"])
        self.assertEqual(len(answer["supporting_events"]), 3)

    def test_alert_answer_links_latest_evidence_frame(self):
        telemetry = {
            "zone": "main_gate",
            "lat": 1,
            "lon": 1,
            "alt_m": 8,
            "battery_pct": 80,
        }
        self.api.handle(
            "POST",
            "/api/frames",
            {
                "frame_id": "person-start",
                "ts": "2026-12-06T00:00:00Z",
                "frame_text": "A person remains at the main gate",
                "telemetry": telemetry,
            },
        )
        self.api.handle(
            "POST",
            "/api/frames",
            {
                "frame_id": "person-current",
                "ts": "2026-12-06T00:06:00Z",
                "frame_text": "A person remains at the main gate",
                "telemetry": telemetry,
            },
        )

        answer = self.api.handle(
            "POST", "/api/ask", {"question": "Any alerts after midnight?"}
        )
        self.assertIn("person-current", [row["frame_id"] for row in answer["supporting_events"]])

    def test_demo_seed_runs_only_once_for_an_empty_database(self):
        self.assertTrue(seed_demo_data_if_empty(self.api.service))

        frames = self.api.handle("GET", "/api/frames")
        self.assertEqual(len(frames), 3)
        self.assertEqual(
            {frame["frame_id"] for frame in frames},
            {
                "demo-truck-garage-001",
                "demo-person-gate-001",
                "demo-person-gate-002",
            },
        )
        self.assertFalse(seed_demo_data_if_empty(self.api.service))
        self.assertEqual(self.api.handle("GET", "/api/summary")["stats"]["frames"], 3)

    def test_demo_seed_preserves_existing_frames(self):
        self.api.handle(
            "POST",
            "/api/frames",
            {
                "frame_id": "existing-frame",
                "ts": "2026-12-06T12:00:00Z",
                "frame_text": "An existing sample frame",
                "telemetry": {"zone": "garage"},
            },
        )

        self.assertFalse(seed_demo_data_if_empty(self.api.service))
        frames = self.api.handle("GET", "/api/frames")
        self.assertEqual([frame["frame_id"] for frame in frames], ["existing-frame"])

    def test_frontend_and_api_are_served_on_the_same_port(self):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.api)
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base_url + "/") as response:
                self.assertEqual(response.status, 200)
                self.assertIn("text/html", response.headers["Content-Type"])
            with urlopen(base_url + "/app.js") as response:
                self.assertEqual(response.status, 200)
                self.assertIn(b'new URL("./api"', response.read())
            with urlopen(base_url + "/api/summary") as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())["stats"]["frames"], 0)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
