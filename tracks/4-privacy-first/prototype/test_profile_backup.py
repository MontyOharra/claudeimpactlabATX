"""Profile answers move to a new phone in a box the server can't open.

    python -m unittest tracks/4-privacy-first/prototype/test_profile_backup.py -v

No server needed. PBKDF2 runs with few rounds here so the suite stays fast; the demo uses the full count.
"""
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import profile_backup as pb  # noqa: E402
import recovery_phrase as rp  # noqa: E402

ROUNDS = 1000
MARKERS = json.loads((pb.privacy_gate.MARKER_PATH).read_text(encoding="utf-8"))["all_markers"]


class ProfileBackup(unittest.TestCase):
    def setUp(self):
        self.server = pb.BackupServer()
        self.a = pb.Phone("phone-a", ROUNDS)
        self.handle, self.secret = self.a.create_account(self.server)
        self.a.profile = dict(pb.DEMO_PROFILE)
        self.a.back_up(self.server)

    def _box(self) -> bytes:
        return bytes.fromhex(next(iter(self.server.stored()["accounts"].values()))["profile_backup"])

    def test_profile_moves_to_the_new_phone(self):
        b = pb.Phone("phone-b", ROUNDS)
        new_secret = b.restore(self.server, self.handle, self.secret)
        self.assertEqual(b.profile, self.a.profile)
        self.assertNotEqual(rp.normalize(new_secret), rp.normalize(self.secret))

    def test_server_holds_nothing_readable(self):
        dump = json.dumps(self.server.stored())
        terms = list(pb.CANARIES) + list(pb.DEMO_PROFILE) + ["hiking", "board games", self.handle, self.secret]
        self.assertEqual(pb.find_plain(dump, terms), [])
        self.assertEqual(sorted(next(iter(self.server.stored()["accounts"].values()))),
                         ["profile_backup", "sign_in_verifier"])

    def test_sign_in_key_cannot_open_the_box(self):
        keys = pb.Keys(self.handle, self.secret, ROUNDS)
        with self.assertRaises(pb.Refused):
            pb.open_box(self._box(), keys.sign_in)
        self.assertNotEqual(keys.sign_in, keys._backup)

    def test_old_secret_is_dead_after_the_move(self):
        old = pb.Keys(self.handle, self.secret, ROUNDS)
        b = pb.Phone("phone-b", ROUNDS)
        new_secret = b.restore(self.server, self.handle, self.secret)
        with self.assertRaises(pb.Refused):
            self.server.get_backup(self.handle, old.sign_in)
        with self.assertRaises(pb.Refused):
            old.open(self._box())
        self.assertEqual(pb.Keys(self.handle, new_secret, ROUNDS).open(self._box()), self.a.profile)
        with self.assertRaises(pb.Refused):   # the old phone can't overwrite the backup either
            self.a.back_up(self.server)

    def test_wrong_secret_changes_nothing(self):
        before = self.server.stored()["accounts"]
        b = pb.Phone("phone-b", ROUNDS)
        with self.assertRaises(pb.Refused):
            b.restore(self.server, self.handle, rp.draw_secret())
        self.assertEqual(self.server.stored()["accounts"], before)
        self.assertEqual(b.profile, {})
        self.assertIsNone(b.secret)

    def test_unknown_handle_and_wrong_secret_get_the_same_reply(self):
        wrong = pb.Keys(self.handle, rp.draw_secret(), ROUNDS).sign_in
        self.assertEqual(pb.server_reply(lambda: self.server.get_backup(self.handle, wrong)),
                         pb.server_reply(lambda: self.server.get_backup(rp.draw_handle(), wrong)))

    def test_changed_or_cut_box_is_refused(self):
        keys, box = pb.Keys(self.handle, self.secret, ROUNDS), self._box()
        for i in (0, 5, 40, len(box) - 1):
            bad = bytearray(box)
            bad[i] ^= 1
            with self.assertRaises(pb.Refused, msg=f"byte {i}"):
                keys.open(bytes(bad))
        for bad in (box[:-1], box[:100], b"", box + b"\0"):
            with self.assertRaises(pb.Refused):
                keys.open(bad)

    def test_a_changed_box_on_the_server_does_not_rotate_the_secret(self):
        acct = next(iter(self.server._accounts.values()))
        bad = bytearray(self._box())
        bad[60] ^= 1
        acct["profile_backup"] = bytes(bad).hex()
        before = dict(acct)
        with self.assertRaises(pb.Refused):
            pb.Phone("phone-b", ROUNDS).restore(self.server, self.handle, self.secret)
        self.assertEqual(acct, before)   # the member's secret still works; nothing was replaced

    def test_box_size_hides_how_much_was_filled_in(self):
        k = pb.Keys(self.handle, self.secret, ROUNDS)
        self.assertEqual(len(k.seal({})), len(k.seal(pb.DEMO_PROFILE)))
        self.assertNotEqual(k.seal(pb.DEMO_PROFILE), k.seal(pb.DEMO_PROFILE))   # fresh nonce each time

    def test_server_refuses_a_box_with_the_wrong_shape(self):
        keys = pb.Keys(self.handle, self.secret, ROUNDS)
        for bad in (b"hello", json.dumps(pb.DEMO_PROFILE).encode(), self._box()[:-7], b"pb1" + bytes(70000)):
            with self.assertRaises(pb.Refused):
                self.server.put_backup(self.handle, keys.sign_in, bad)

    def test_enroll_only_once(self):
        with self.assertRaises(pb.Refused):
            self.server.enroll(self.handle, b"another key")

    def test_account_with_no_backup_still_moves(self):
        c = pb.Phone("phone-c", ROUNDS)
        handle, secret = c.create_account(self.server)
        d = pb.Phone("phone-d", ROUNDS)
        d.restore(self.server, handle, secret)
        self.assertEqual(d.profile, {})

    def test_survey_answers_and_markers_are_never_in_the_box_or_the_server(self):
        self.a.surveys_done_here.append("wellbeing-short")
        self.a.back_up(self.server)
        b = pb.Phone("phone-b", ROUNDS)
        b.restore(self.server, self.handle, self.secret)
        self.assertEqual(b.surveys_done_here, [])
        self.assertNotIn("wellbeing-short", json.dumps(b.profile))
        self.assertEqual(pb.find_plain(json.dumps(self.server.stored()), MARKERS + ["wellbeing-short"]), [])

    def test_gate_holds_the_new_field_and_names_it_without_its_value(self):
        acct = next(iter(self.server.stored()["accounts"].values()))
        d = pb.gate_view(acct)
        self.assertFalse(d.ok)
        self.assertIn("profile_backup", d.message)
        self.assertNotIn(acct["profile_backup"][:16], d.message)

    def test_demo_passes_and_prints_no_secret_or_value(self):
        out = io.StringIO()
        self.assertTrue(pb.run_demo(ROUNDS, out))
        text = out.getvalue()
        self.assertEqual(pb.find_plain(text, list(pb.CANARIES) + MARKERS), [])
        self.assertNotIn("FAIL", text)


if __name__ == "__main__":
    unittest.main()
