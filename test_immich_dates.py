"""Run with: python -m unittest"""
import os
import tempfile
import time
import unittest
from unittest import mock

os.environ["DATA_DIR"] = tempfile.mkdtemp()
import immich_dates as app

UID = "a" * 32
NO_DATE, MISMATCH = "No date stored in the photo's metadata", "Metadata date differs from the filename"


class PatternTest(unittest.TestCase):
    def test_patterns(self):
        for name, want in {
            "IMG-20190314-WA0001.jpg": "IMG-YYYYMMDD-WA#",
            "IMG_20190314_153022.jpg": "IMG_YYYYMMDD_hhmmss",
            "2012-04-25 07.40.jpg": "YYYY-MM-DD hh.mm",
            "2019-03-14 15.30.22(1).HEIC": "YYYY-MM-DD hh.mm.ss(#)",
            # not readable as a time, so it must not share a pattern with real times
            "IMG_20190314_153022123.jpg": "IMG_YYYYMMDD_#",
            "holiday.jpg": None,
        }.items():
            self.assertEqual(app.filename_pattern(name), want, name)


class BatchTest(unittest.TestCase):
    def setUp(self):
        app.batches.clear()
        self.con = app.db(UID)
        self.con.execute("DELETE FROM assets")
        app.meta_set(self.con, cfg_url="http://immich", cfg_api_key="k", cfg_tz="Europe/London")
        self.client = app.app.test_client()
        self.client.set_cookie("uid", UID)

    def tearDown(self):
        self.con.close()

    def add(self, id, name, reason=NO_DATE):
        self.con.execute("INSERT INTO assets (id, filename, proposed, reason) VALUES (?, ?, ?, ?)",
                         (id, name, app.parse_filename(name), reason))
        self.con.commit()

    def run_batch(self, id, ok=True, skipped=()):
        with mock.patch.object(app, "api", return_value=mock.Mock(ok=ok, status_code=401, text="no")) as api:
            r = self.client.post(f"/api/approve-matching/{id}", json={"skipped": list(skipped)})
            self.assertEqual(r.status_code, 200)
            while self.client.get("/api/approve-matching/status").json["running"]:
                time.sleep(0.01)
        return {c.args[2].split("/")[-1]: c.kwargs["json"]["dateTimeOriginal"] for c in api.call_args_list}

    def test_only_same_pattern_and_reason(self):
        self.add("a", "IMG-20190314-WA0001.jpg")
        self.add("b", "IMG-20190714-WA0002.jpg")
        self.add("skipped", "IMG-20190315-WA0003.jpg")
        self.add("has_date", "IMG-20190316-WA0004.jpg", MISMATCH)
        self.add("other", "IMG_20190314_153022.jpg")
        self.assertEqual(self.client.get("/api/next?skipped=skipped").json["matching"], 2)
        self.assertEqual(self.run_batch("a", skipped=["skipped"]), {
            "a": "2019-03-14T12:00:00+00:00", "b": "2019-07-14T12:00:00+01:00"})
        left = {r["id"] for r in self.con.execute("SELECT id FROM assets WHERE status='pending'")}
        self.assertEqual(left, {"skipped", "has_date", "other"})

    def test_stops_when_immich_keeps_failing(self):
        for i in range(20):
            self.add(f"x{i}", f"IMG-20190314-WA{i:04}.jpg")
        self.assertEqual(len(self.run_batch("x0", ok=False)), app.MAX_FAILS_IN_A_ROW)
        self.assertEqual(self.client.get("/api/stats").json["pending"], 20)

    def test_refused_while_scanning(self):
        self.add("a", "IMG-20190314-WA0001.jpg")
        with mock.patch.dict(app.scans, {UID: {"running": True}}):
            self.assertEqual(self.client.post("/api/approve-matching/a", json={}).status_code, 409)


if __name__ == "__main__":
    unittest.main()
