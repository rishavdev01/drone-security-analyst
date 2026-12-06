import base64
import io
import json
import os
import sqlite3
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from drone_security.api import DroneSecurityAPI
from drone_security.core import DroneSecurityStore
from drone_security.vision import (
    GeminiFlashProvider,
    LocalYoloProvider,
    VisionAnalyzer,
    VisionQuotaError,
    VisionUnavailableError,
)


class FakeLocalProvider:
    model_name = "fake-yolo"

    def __init__(self, make_model_confidence=0.84):
        self.calls = 0
        self.make_model_confidence = make_model_confidence

    def analyze_image(self, image_bytes):
        self.calls += 1
        return {
            "description": "A blue truck is visible at the property.",
            "detections": [
                {
                    "type": "vehicle",
                    "vehicle_class": "truck",
                    "color": "blue",
                    "color_confidence": 0.9,
                    "make_model": "Ford F150",
                    "make_model_confidence": self.make_model_confidence,
                    "action": "parked",
                    "confidence": 0.93,
                    "bbox": [0.1, 0.1, 0.4, 0.4],
                    "zone_suggestion": "garage",
                }
            ],
        }


class FakeGeminiProvider:
    def __init__(self, quota=False):
        self.quota = quota
        self.calls = 0

    def analyze_image(self, image_bytes):
        self.calls += 1
        if self.quota:
            raise VisionQuotaError("rate limit")
        return {
            "description": "A truck is visible.",
            "detections": [
                {
                    "type": "vehicle",
                    "vehicle_class": "truck",
                    "color": "blue",
                    "color_confidence": 0.9,
                    "make_model": "Ford F150",
                    "make_model_confidence": 0.9,
                    "action": "",
                    "confidence": 0.95,
                    "bbox": [0.1, 0.1, 0.4, 0.4],
                    "zone_suggestion": "garage",
                }
            ],
        }

    def summarize(self, frames):
        if self.quota:
            raise VisionQuotaError("rate limit")
        return "A blue truck was seen. A person was also seen."


class VisionTests(unittest.TestCase):
    def setUp(self):
        handle, self.database = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        os.unlink(self.database)
        self.store = DroneSecurityStore(self.database)
        self.directory = tempfile.TemporaryDirectory()
        self.zones_path = Path(self.directory.name) / "zones.json"
        self.zones_path.write_text(
            json.dumps(
                {
                    "coordinate_space": "normalized",
                    "zones": [
                        {
                            "name": "main_gate",
                            "polygon": [
                                [0, 0],
                                [0.5, 0],
                                [0.5, 0.5],
                                [0, 0.5],
                            ],
                        },
                        {"name": "garage", "polygon": []},
                    ],
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()
        os.unlink(self.database)

    def test_confidence_gates_make_model_and_polygon_overrides_zone_suggestion(self):
        analyzer = VisionAnalyzer(
            self.store,
            zones_path=self.zones_path,
            local_provider=FakeLocalProvider(),
            environ={},
        )

        result = analyzer.analyze_image(b"frame bytes")
        detection = result["detections"][0]

        self.assertEqual(detection["zone"], "main_gate")
        self.assertEqual(detection["zone_suggestion"], "garage")
        self.assertEqual(detection["attrs"]["vehicle_class"], "truck")
        self.assertEqual(detection["attrs"]["colour"], "blue")
        self.assertIsNone(detection["attrs"]["make_model"])

    def test_same_frame_hash_uses_cached_analysis(self):
        local = FakeLocalProvider()
        analyzer = VisionAnalyzer(
            self.store,
            zones_path=self.zones_path,
            local_provider=local,
            environ={},
        )

        analyzer.analyze_image(b"same frame")
        analyzer.analyze_image(b"same frame")

        self.assertEqual(local.calls, 1)

    def test_confident_make_model_is_retained_at_threshold(self):
        analyzer = VisionAnalyzer(
            self.store,
            zones_path=self.zones_path,
            local_provider=FakeLocalProvider(make_model_confidence=0.85),
            environ={},
        )

        detection = analyzer.analyze_image(b"confident vehicle")["detections"][0]

        self.assertEqual(detection["attrs"]["make_model"], "Ford F150")

    def test_empty_zone_polygons_leave_final_zone_unknown(self):
        self.zones_path.write_text(
            json.dumps(
                {
                    "coordinate_space": "normalized",
                    "zones": [{"name": "main_gate", "polygon": []}],
                }
            ),
            encoding="utf-8",
        )
        analyzer = VisionAnalyzer(
            self.store,
            zones_path=self.zones_path,
            local_provider=FakeLocalProvider(),
            environ={},
        )

        detection = analyzer.analyze_image(b"unmapped frame")["detections"][0]

        self.assertIsNone(detection["zone"])
        self.assertEqual(detection["zone_suggestion"], "garage")

    def test_quota_falls_back_to_local_and_summary_is_one_sentence(self):
        local = FakeLocalProvider()
        gemini = FakeGeminiProvider(quota=True)
        analyzer = VisionAnalyzer(
            self.store,
            zones_path=self.zones_path,
            local_provider=local,
            gemini_factory=lambda key, model: gemini,
            environ={"GEMINI_API_KEY": "test-key"},
        )

        result = analyzer.analyze_image(b"frame bytes")
        repeated_quota_frame = analyzer.analyze_image(b"a different frame")
        summary, provider = analyzer.summarize([])

        self.assertEqual(result["provider"], "local_yolo")
        self.assertEqual(repeated_quota_frame["provider"], "local_yolo")
        self.assertEqual(local.calls, 2)
        self.assertEqual(gemini.calls, 1)
        self.assertEqual(provider, "local_yolo")
        self.assertEqual(summary.count("."), 1)

    def test_gemini_retries_rate_limit_with_bounded_backoff(self):
        calls = []
        delays = []

        def rate_limited_request(request, timeout):
            calls.append(request)
            headers = Message()
            headers["Retry-After"] = "0"
            raise HTTPError(
                request.full_url,
                429,
                "rate limited",
                headers,
                io.BytesIO(b'{"error":{"status":"RESOURCE_EXHAUSTED"}}'),
            )

        provider = GeminiFlashProvider(
            "test-key",
            request_fn=rate_limited_request,
            sleep_fn=delays.append,
        )

        with self.assertRaises(VisionQuotaError):
            provider.analyze_image(b"frame bytes")

        self.assertEqual(len(calls), 3)
        self.assertEqual(delays, [1.0, 2.0])

    def test_gemini_sends_json_schema_and_parses_structured_response(self):
        requests = []
        expected = {"description": "A person is visible.", "detections": []}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def read(self):
                return json.dumps(
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [{"text": json.dumps(expected)}]
                                }
                            }
                        ]
                    }
                ).encode("utf-8")

        def request_fn(request, timeout):
            requests.append((request, timeout))
            return Response()

        provider = GeminiFlashProvider("secret-test-key", request_fn=request_fn)

        result = provider.analyze_image(b"sample")

        self.assertEqual(result, expected)
        request, timeout = requests[0]
        payload = json.loads(request.data)
        self.assertEqual(request.get_header("X-goog-api-key"), "secret-test-key")
        self.assertEqual(timeout, 60)
        self.assertEqual(payload["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(
            base64.b64decode(payload["contents"][0]["parts"][1]["inlineData"]["data"]),
            b"sample",
        )

    def test_yolo_dependency_failure_is_reported(self):
        with patch.dict("sys.modules", {"cv2": None}):
            with self.assertRaisesRegex(VisionUnavailableError, "Local YOLO is unavailable"):
                LocalYoloProvider().analyze_image(b"frame bytes")

    def test_video_api_indexes_detected_frame_and_persists_summary(self):
        api = DroneSecurityAPI(self.database)
        api.vision = VisionAnalyzer(
            api.service.store,
            zones_path=self.zones_path,
            local_provider=FakeLocalProvider(),
            environ={},
        )
        try:
            upload_id = "upload_test123"
            image_data = "data:image/jpeg;base64," + base64.b64encode(
                b"frame bytes"
            ).decode("ascii")
            frame = api.handle(
                "POST",
                "/api/video/analyze-frame",
                {
                    "upload_id": upload_id,
                    "frame_id": f"{upload_id}_0001",
                    "ts": "2026-12-06T22:00:00Z",
                    "image_data": image_data,
                },
            )
            summary = api.handle(
                "POST",
                "/api/video/summary",
                {"upload_id": upload_id},
            )
            stored = api.handle(
                "GET",
                f"/api/video/summary?upload_id={upload_id}",
            )
            latest = api.handle("GET", "/api/video/summary")
            dashboard = api.handle("GET", "/api/summary")

            self.assertEqual(frame["detections"][0]["zone"], "main_gate")
            self.assertEqual(frame["detections"][0]["attrs"]["vehicle_class"], "truck")
            self.assertTrue(any(alert["rule"] == "data_quality" for alert in frame["alerts"]))
            self.assertEqual(summary["frame_count"], 1)
            self.assertEqual(stored["summary"], summary["summary"])
            self.assertEqual(latest["upload_id"], upload_id)
            self.assertEqual(dashboard["video_summary"], summary["summary"])
        finally:
            api.close()

    def test_existing_detection_schema_is_migrated_additively(self):
        handle, database = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        try:
            connection = sqlite3.connect(database)
            connection.executescript(
                """
                CREATE TABLE detections (
                    detection_id TEXT PRIMARY KEY,
                    frame_id TEXT NOT NULL,
                    entity_id TEXT,
                    type TEXT NOT NULL,
                    attrs TEXT NOT NULL,
                    zone TEXT,
                    action TEXT,
                    confidence REAL NOT NULL,
                    possible_match TEXT
                );
                INSERT INTO detections
                    (detection_id, frame_id, type, attrs, confidence)
                VALUES ('det_old', 'frame_old', 'vehicle', '{}', 0.8);
                """
            )
            connection.commit()
            connection.close()

            migrated = DroneSecurityStore(database)
            try:
                columns = {
                    row["name"]
                    for row in migrated.connection.execute("PRAGMA table_info(detections)")
                }
                old_row = migrated.connection.execute(
                    "SELECT detection_id FROM detections WHERE detection_id = 'det_old'"
                ).fetchone()
                self.assertIn("bbox", columns)
                self.assertIn("zone_suggestion", columns)
                self.assertIn("make_model_confidence", columns)
                self.assertIsNotNone(old_row)
            finally:
                migrated.close()
        finally:
            os.unlink(database)


if __name__ == "__main__":
    unittest.main()
