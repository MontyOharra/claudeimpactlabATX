"""Handle + secret phrase recovery: collisions, typing, generic failures, backoff, rotation, storage. No server.

    python -m unittest tracks/4-privacy-first/prototype/test_recovery_phrase.py -v
"""
import hashlib
import io
import json
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recovery_phrase as rp  # noqa: E402

FAST = 1000  # PBKDF2 rounds for tests; production default is rp.PBKDF2_ROUNDS


def registry(**kw):
    clock = rp.FakeClock(1000.0)
    return rp.PhraseRegistry(pepper=b"test-pepper", clock=clock, rounds=FAST, rng=random.Random(5), **kw), clock


class Wordlist(unittest.TestCase):
    def test_at_least_512_unique_plain_words(self):
        self.assertGreaterEqual(len(set(rp.WORDLIST)), 512)
        self.assertEqual(len(rp.WORDLIST), len(set(rp.WORDLIST)))
        for w in rp.WORDLIST:
            self.assertRegex(w, r"^[a-z]{3,8}$")

    def test_no_blocked_substrings(self):
        for w in rp.WORDLIST:
            for b in rp.BLOCKED:
                self.assertNotIn(b, w.upper(), w)

    def test_no_two_words_one_typo_apart(self):
        for w in rp.WORDLIST:
            self.assertEqual(rp._edits1(w) & rp.WORDSET, set(), w)

    def test_generated_phrases_are_clean_joined_either_way(self):
        rng = random.Random(1)
        for _ in range(3000):
            for phrase in (rp.draw_handle(rng), rp.draw_secret(rng)):
                for form in (phrase, phrase.replace("-", "")):
                    self.assertFalse(any(b in form.upper() for b in rp.BLOCKED), "blocked string formed")
            self.assertNotIn(int(rp.draw_handle(rng)[-2:]), rp.BAD_NUMBERS)


class NoCollisions(unittest.TestCase):
    def test_repeating_rng_takes_the_retry_path(self):
        reg, _ = registry()
        handles = [reg.new_account(random.Random(7))[0] for _ in range(25)]   # same stream every time
        self.assertEqual(len(set(handles)), 25)
        self.assertEqual(reg.stats["taken_redraws"], sum(range(25)))          # 0 + 1 + ... + 24
        self.assertEqual(len(reg.stored()["accounts"]), 25)

    def test_many_accounts_never_share_a_handle(self):
        reg, _ = registry()
        handles = [reg.new_account()[0] for _ in range(1500)]
        self.assertEqual(len(set(handles)), 1500)

    def test_simulated_retry_rate_is_tiny(self):
        sim = rp.simulate_draws(20_000, seed=3)
        self.assertLess(sim["taken_redraws"], 5)


class Typing(unittest.TestCase):
    def test_case_spaces_and_dashes(self):
        want = "maple-river-lantern-42"
        for typed in ("maple-river-lantern-42", "Maple River Lantern 42", "  MAPLE__river--lantern  42 ",
                      "maple river lantern42", "maple—river–lantern—42", "maple.river.lantern.42"):
            self.assertEqual(rp.normalize(typed, "handle"), want, typed)
        self.assertEqual(rp.normalize("maple river lantern 7", "handle"), "maple-river-lantern-07")
        self.assertEqual(rp.normalize("Apple  BAGEL-badger_ink, quilt", "secret"), "apple-bagel-badger-ink-quilt")

    def test_wrong_shapes(self):
        for typed in ("maple river lantern", "maple river 42", "42 maple river lantern", "maple river lantern 420"):
            with self.assertRaises(rp.PhraseFormatError):
                rp.normalize(typed, "handle")
        for typed in ("apple bagel badger ink", "apple bagel badger ink quilt yarn", "apple bagel badger ink 4"):
            with self.assertRaises(rp.PhraseFormatError):
                rp.normalize(typed, "secret")

    def test_did_you_mean_never_echoes_the_typo(self):
        with self.assertRaises(rp.PhraseFormatError) as cm:
            rp.normalize("apple bagel lantren ink quilt", "secret")
        e = cm.exception
        self.assertEqual(e.problems, [{"position": 3, "did_you_mean": ["lantern"]}])
        self.assertNotIn("lantren", str(e) + json.dumps(e.problems))
        self.assertNotIn("apple", str(e))

    def test_suggest(self):
        self.assertEqual(rp.suggest("lantren"), ["lantern"])     # swapped letters
        self.assertEqual(rp.suggest("lanterns"), ["lantern"])    # extra letter
        self.assertEqual(rp.suggest("Lantern"), ["lantern"])
        self.assertEqual(rp.suggest("qqqqzz"), [])

    def test_order_matters(self):
        reg, _ = registry()
        h, s = reg.new_account()
        w = s.split("-")
        r = reg.recover(h, "-".join([w[1], w[0]] + w[2:]), "dev-1")
        self.assertEqual(r["error"], "no_match")

    def test_off_list_word_is_not_an_attempt(self):
        reg, _ = registry()
        h, s = reg.new_account()
        w = s.split("-")
        typo = rp._typo(w[0])
        r = reg.recover(h, "-".join([typo] + w[1:]), "dev-1")
        self.assertEqual((r["error"], r["attempt_counted"]), ("check_your_words", False))
        self.assertNotIn(typo, json.dumps(r) + json.dumps(reg.log))
        self.assertTrue(reg.recover(h, s, "dev-1")["ok"])        # no wait was imposed


class GenericFailure(unittest.TestCase):
    def test_unknown_handle_and_wrong_secret_look_the_same(self):
        reg, _ = registry()
        h, s = reg.new_account()
        unknown = rp.draw_handle(random.Random(11))
        wrong = rp.draw_secret(random.Random(12))
        a = reg.recover(h, wrong, "dev-1")
        b = reg.recover(unknown, wrong, "dev-2")
        self.assertFalse(a["ok"])
        self.assertEqual(a, b)

    def test_unknown_handle_costs_the_same_kdf_work(self):
        reg, _ = registry()
        h, _ = reg.new_account()
        unknown = rp.draw_handle(random.Random(11))
        wrong = rp.draw_secret(random.Random(12))
        calls = []
        real = hashlib.pbkdf2_hmac
        with mock.patch.object(rp.hashlib, "pbkdf2_hmac", side_effect=lambda *a: calls.append(a[3]) or real(*a)):
            reg.recover(h, wrong, "dev-1")
            reg.recover(unknown, wrong, "dev-2")
        self.assertEqual(calls, [FAST, FAST])

    def test_backoff_is_the_same_for_unknown_handles(self):
        reg, clock = registry()
        unknown = rp.draw_handle(random.Random(11))
        wrong = rp.draw_secret(random.Random(12))
        self.assertEqual(reg.recover(unknown, wrong, "d")["retry_after_seconds"], 1)
        self.assertEqual(reg.recover(unknown, wrong, "d")["error"], "wait")


class Backoff(unittest.TestCase):
    def test_backoff_grows_then_caps_and_the_owner_gets_in(self):
        reg, clock = registry()
        h, s = reg.new_account()
        rng = random.Random(3)
        waits = []
        for i in range(8):
            if i:
                clock.advance(waits[-1])
            r = reg.recover(h, rp.draw_secret(rng), f"attacker-{i}")   # fresh device ids don't help
            self.assertTrue(r["attempt_counted"])
            waits.append(r["retry_after_seconds"])
        self.assertEqual(waits, [1, 2, 4, 8, 16, 30, 30, 30])
        for _ in range(50):                                           # spam during the wait
            r = reg.recover(h, rp.draw_secret(rng), "attacker-x")
            self.assertEqual((r["error"], r["attempt_counted"]), ("wait", False))
        self.assertEqual(r["retry_after_seconds"], 30)                # not extended
        r = reg.recover(h, s, "owner-new-phone")                       # even the right secret waits...
        self.assertEqual(r["error"], "wait")
        self.assertLessEqual(r["retry_after_seconds"], rp.BACKOFF_CAP)
        clock.advance(r["retry_after_seconds"])
        r = reg.recover(h, s, "owner-new-phone")                       # ...but seconds, not 15 minutes
        self.assertTrue(r["ok"])
        self.assertEqual(r["failed_attempts_since_last_sign_in"], 8)
        self.assertEqual(reg.stored()["handle_limits"], {})              # streak cleared on sign-in

    def test_a_quiet_hour_resets_the_streak(self):
        reg, clock = registry()
        h, _ = reg.new_account()
        rng = random.Random(4)
        for i in range(5):
            clock.advance(40)
            reg.recover(h, rp.draw_secret(rng), "d")
        clock.advance(rp.QUIET_RESET + 1)
        self.assertEqual(reg.recover(h, rp.draw_secret(rng), "d")["retry_after_seconds"], 1)

    def test_device_counter_slows_one_install_spraying_handles(self):
        reg, clock = registry()
        rng = random.Random(6)
        for _ in range(rp.DEVICE_FREE_FAILS):
            r = reg.recover(rp.draw_handle(rng), rp.draw_secret(rng), "sprayer")
            self.assertEqual(r["retry_after_seconds"], 1)
        r = reg.recover(rp.draw_handle(rng), rp.draw_secret(rng), "sprayer")
        self.assertEqual(r["error"], "no_match")
        r = reg.recover(rp.draw_handle(rng), rp.draw_secret(rng), "sprayer")
        self.assertEqual(r["error"], "wait")                          # this device waits on a new handle
        r = reg.recover(rp.draw_handle(rng), rp.draw_secret(rng), "someone-else")
        self.assertEqual(r["error"], "no_match")                      # other devices don't
        clock.advance(rp.DEVICE_WINDOW + 1)
        r = reg.recover(rp.draw_handle(rng), rp.draw_secret(rng), "sprayer")
        self.assertEqual(r["error"], "no_match")


class Rotation(unittest.TestCase):
    def test_rotation_invalidates_the_old_secret(self):
        reg, clock = registry()
        h, s = reg.new_account()
        r = reg.recover(h, s, "phone-b")
        self.assertTrue(r["ok"] and r["shown_once"])
        new = r["new_secret"]
        self.assertNotEqual(new, s)
        self.assertEqual(reg.recover(h, s, "phone-b")["error"], "no_match")
        clock.advance(5)
        r2 = reg.recover(h, new, "phone-b")
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["account_id"], r["account_id"])


class Storage(unittest.TestCase):
    def test_nothing_stored_in_plain_form(self):
        reg, clock = registry()
        issued, devices = [], ["phone-a", "phone-b", "install-zz"]
        for _ in range(5):
            issued += reg.new_account()
        h, s = issued[0], issued[1]
        w = s.split("-")
        reg.recover(h, "-".join([rp._typo(w[0])] + w[1:]), devices[0])
        reg.recover(h, rp.draw_secret(random.Random(1)), devices[2])
        clock.advance(2)
        r = reg.recover(h, s, devices[1])
        issued.append(r["new_secret"])
        dump = json.dumps(reg.stored())
        for phrase in issued:
            for form in rp._plain_forms(phrase):
                self.assertNotIn(form, dump)
        for d in devices:
            self.assertNotIn(d, dump)
        for acct in reg.stored()["accounts"].values():
            self.assertEqual(set(acct), {"account_id", "secret_verifier", "failed_since_sign_in"})
            self.assertTrue(acct["secret_verifier"].startswith(f"pbkdf2_sha256${FAST}$"))

    def test_index_depends_on_the_pepper(self):
        a = rp.PhraseRegistry(pepper=b"one", rounds=FAST)
        b = rp.PhraseRegistry(pepper=b"two", rounds=FAST)
        self.assertNotEqual(a._key("handle", "maple-river-lantern-42"), b._key("handle", "maple-river-lantern-42"))

    def test_pepper_from_environment(self):
        with mock.patch.dict(rp.os.environ, {rp.PEPPER_ENV: "from-a-secret-store"}):
            self.assertEqual(rp.PhraseRegistry(rounds=FAST).pepper_source, "environment")
        with mock.patch.dict(rp.os.environ, {}, clear=True):
            self.assertEqual(rp.PhraseRegistry(rounds=FAST).pepper_source, "dev default")


class Demo(unittest.TestCase):
    def test_demo_passes(self):
        buf = io.StringIO()
        self.assertTrue(rp.run_demo(rounds=FAST, out=buf, n_draws=5000))
        text = buf.getvalue()
        self.assertIn("RESULT: PASS", text)
        self.assertIn("0 found", text)


if __name__ == "__main__":
    unittest.main()
