import os
import tempfile
import unittest

from drone_security.core import DroneSecurityService


class DroneSecurityTests(unittest.TestCase):
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".db")
        os.close(handle)
        os.unlink(self.path)
        self.service = DroneSecurityService(self.path)

    def tearDown(self):
        self.service.close()
        os.unlink(self.path)

    def test_ingest_and_after_hours_person_alert(self):
        result = self.service.ingest_frame(
            "2026-12-06T22:01:00Z",
            "A person remains at the main gate",
            {
                "zone": "main_gate",
                "lat": 1.0,
                "lon": 1.0,
                "alt_m": 12,
                "battery_pct": 80,
            },
        )
        self.assertEqual(result["frame_id"][:6], "frame_")
        self.assertTrue(any(a["rule"] == "after_hours_presence" for a in result["alerts"]))

    def test_missing_telemetry_and_text_search(self):
        result = self.service.ingest_frame(
            "2026-12-06T12:00:00Z",
            "A blue Ford F150 is parked in the garage",
            None,
        )
        self.assertTrue(any(a["rule"] == "data_quality" for a in result["alerts"]))
        found = self.service.store.search_frames_text("blue ford")
        self.assertEqual(len(found), 1)

    def test_incomplete_telemetry_is_flagged_and_frame_is_kept(self):
        result = self.service.ingest_frame(
            "2026-12-06T12:00:00Z",
            "A person is at the driveway",
            {"zone": "driveway", "battery_pct": 70},
        )
        data_quality = next(alert for alert in result["alerts"] if alert["rule"] == "data_quality")
        self.assertIn("lat is missing", data_quality["message"])
        self.assertIn("alt_m is missing", data_quality["message"])
        self.assertTrue(self.service.store.frame_exists(result["frame_id"]))

    def test_telemetry_mismatch(self):
        result = self.service.ingest_frame(
            "2026-12-06T12:00:00Z",
            "A vehicle is in the driveway",
            {
                "zone": "garage",
                "lat": 1.0,
                "lon": 1.0,
                "alt_m": 12,
                "battery_pct": 80,
            },
        )
        self.assertTrue(
            any(a["rule"] == "telemetry_video_mismatch" for a in result["alerts"])
        )

    def test_named_vehicle_is_not_object(self):
        result = self.service.ingest_frame(
            "2026-12-06T12:00:00Z",
            "A blue Ford F150 is parked in the garage",
            {
                "zone": "garage",
                "lat": 1.0,
                "lon": 1.0,
                "alt_m": 12,
                "battery_pct": 80,
            },
        )
        self.assertEqual(result["detections"][0]["type"], "vehicle")
        self.assertEqual(result["detections"][0]["attrs"]["make_model"], "ford f150")

    def test_generated_frame_has_canonical_timestamp(self):
        first = self.service.ingest_frame(
            "2026-12-06T12:00:00Z",
            "A person at the front door",
            {
                "zone": "front_door",
                "lat": 1.0,
                "lon": 1.0,
                "alt_m": 12,
                "battery_pct": 80,
            },
        )
        self.assertEqual(first["ts"], "2026-12-06T12:00:00Z")

    def test_person_tracking_triggers_loitering_with_frame_evidence(self):
        telemetry = {
            "zone": "main_gate",
            "lat": 1.0,
            "lon": 1.0,
            "alt_m": 12,
            "battery_pct": 80,
        }
        first = self.service.ingest_frame(
            "2026-12-06T12:00:00Z",
            "A person remains at the main gate",
            telemetry,
            "source-frame-1",
        )
        second = self.service.ingest_frame(
            "2026-12-06T12:06:00Z",
            "A person remains at the main gate",
            telemetry,
            "source-frame-2",
        )

        loitering = next(alert for alert in second["alerts"] if alert["rule"] == "loitering")
        self.assertEqual(first["detections"][0]["entity_id"], second["detections"][0]["entity_id"])
        self.assertEqual(loitering["severity"], "medium")
        self.assertEqual(loitering["evidence"], ["source-frame-1", "source-frame-2"])
        self.assertEqual(loitering["duration_seconds"], 360)

    def test_duplicate_source_frame_is_not_processed_twice(self):
        first = self.service.ingest_frame(
            "2026-12-06T12:00:00Z",
            "A person at the front door",
            {
                "zone": "front_door",
                "lat": 1.0,
                "lon": 1.0,
                "alt_m": 12,
                "battery_pct": 80,
            },
            "camera-frame-42",
        )
        duplicate = self.service.ingest_frame(
            "2026-12-06T12:00:01Z",
            "A vehicle at the garage",
            None,
            "camera-frame-42",
        )

        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["ts"], first["ts"])
        self.assertEqual(
            self.service.store.connection.execute("SELECT COUNT(*) FROM frames").fetchone()[0],
            1,
        )

    def test_repeat_vehicle_visits_are_counted_per_day(self):
        frames = [
            ("2026-12-06T12:00:00Z", "garage"),
            ("2026-12-06T12:10:00Z", "driveway"),
            ("2026-12-06T12:20:00Z", "garage"),
        ]
        results = []
        for ts, zone in frames:
            results.append(
                self.service.ingest_frame(
                    ts,
                    f"A blue Ford F150 truck is parked in the {zone}",
                    {
                        "zone": zone,
                        "lat": 1.0,
                        "lon": 1.0,
                        "alt_m": 12,
                        "battery_pct": 80,
                    },
                )
            )

        self.assertEqual(
            len({item["detections"][0]["entity_id"] for item in results}),
            1,
        )
        self.assertTrue(any(alert["rule"] == "repeat_visit" for alert in results[-1]["alerts"]))
        entity_id = results[-1]["detections"][0]["entity_id"]
        self.assertEqual(self.service.store.count_visits(entity_id, "2026-12-06"), 3)
        self.assertEqual(self.service.store.count_visits(entity_id, "2026-12-07"), 0)


if __name__ == "__main__":
    unittest.main()
