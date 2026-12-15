"""The phone outbox holds, checks and batches surveys. No server needed.

    python -m unittest tracks/4-privacy-first/prototype/test_phone_outbox.py -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phone_outbox as po  # noqa: E402

T0 = "2026-11-02T09:00:00-06:00"
GOOD = {"lack_companionship": 2, "feel_left_out": 3, "feel_isolated": 3}


class Outbox(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.send = lambda a: (self.sent.append(a) or (200, {}))

    def test_nothing_is_sent_at_submit_time(self):
        box = po.PhoneOutbox("phone-a")
        box.hold(GOOD, T0)
        r = box.release_due(T0, self.send)
        self.assertEqual((r["sent"], self.sent), (0, []))
        self.assertEqual(box.pending(), 1)

    def test_release_is_a_nightly_batch_on_a_later_day(self):
        for _ in range(50):
            box = po.PhoneOutbox("phone-a")
            box.hold(GOOD, T0)
            rel = box.latest_release_at()
            self.assertGreater(rel[:10], T0[:10])
            self.assertEqual(rel[11:16], "02:00")
            self.assertLessEqual(rel[:10], "2026-11-04")

    def test_released_after_the_batch(self):
        box = po.PhoneOutbox("phone-a")
        box.hold(GOOD, T0)
        r = box.release_due("2026-11-05T09:00:00-06:00", self.send)
        self.assertEqual(r["sent"], 1)
        self.assertEqual(box.pending(), 0)

    def test_identifier_never_leaves_the_phone(self):
        box = po.PhoneOutbox("phone-a")
        box.hold({**GOOD, "email": "someone@example.org"}, T0)
        r = box.release_due("2026-11-05T09:00:00-06:00", self.send)
        self.assertEqual((r["sent"], r["held_by_check"], self.sent), (0, 1, []))

    def test_relay_log_has_counts_only(self):
        box = po.PhoneOutbox("phone-a")
        box.hold({**GOOD, "anything_else": "DEMO_PRIVATE_64 not out yet"}, T0)
        before = po.RELAY_LOG.read_text() if po.RELAY_LOG.exists() else ""
        box.release_due("2026-11-05T09:00:00-06:00", self.send)
        added = po.RELAY_LOG.read_text()[len(before):]
        self.assertIn("released=1", added)
        for bad in ("DEMO_PRIVATE_64", "phone-a", "anon-"):
            self.assertNotIn(bad, added)


if __name__ == "__main__":
    unittest.main()
