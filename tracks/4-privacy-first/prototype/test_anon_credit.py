"""Blind-signature tokens count people, not records, and pay credits without naming the survey.

    python -m unittest tracks/4-privacy-first/prototype/test_anon_credit.py -v

No server needed. Keys are made once per class (2048-bit), so the suite runs in a few seconds.
"""
import json
import secrets
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anon_credit as ac  # noqa: E402

PERIOD = "2026-W50"
ANSWERS = {"lack_companionship": 2, "feel_left_out": 3, "feel_isolated": 3}
SURVEY = "wellbeing-short"


class AnonCredit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.credit_key = ac.RSAKey(2048)
        cls.period_key = ac.RSAKey(2048)

    def setUp(self):
        self.store = ac.ResearchStore(self.credit_key)
        self.acct = ac.AccountServer(self.store.credit_public())
        self.store.trust_period(PERIOD, self.acct.open_period(PERIOD, key=self.period_key))

    def _answer(self, label="member-1"):
        ph = ac.Phone(label)
        ph.get_token(self.acct, PERIOD)
        ph.submit(self.store, PERIOD, SURVEY, ANSWERS)
        return ph

    def test_valid_flow_pays_exactly_one_credit(self):
        ph = self._answer()
        self.assertEqual(ph.redeem(self.acct), ac.POINTS_PER_CREDIT)
        self.assertEqual(self.acct.points, {"member-1": ac.POINTS_PER_CREDIT})
        self.assertEqual(len(self.store.submissions), 1)
        self.assertEqual(ph.credits, [])

    def test_second_token_refused_when_two_periods_are_open(self):
        """W50, then W51, then W50 again must not give a second W50 token."""
        other = "2026-W51"
        self.store.trust_period(other, self.acct.open_period(other, key=self.credit_key))
        ph = self._answer()
        ph.get_token(self.acct, other)
        with self.assertRaises(ac.Refused):
            ph.get_token(self.acct, PERIOD)
        self.assertEqual(sum(s["period"] == PERIOD for s in self.store.submissions), 1)

    def test_double_submission_same_period_refused(self):
        ph = ac.Phone("member-1")
        ph.get_token(self.acct, PERIOD)
        spent = ph.tokens[PERIOD]
        ph.submit(self.store, PERIOD, SURVEY, ANSWERS)
        with self.assertRaises(ac.Refused):
            ac.replay_token(self.store, PERIOD, spent)           # replay the spent token
        with self.assertRaises(ac.Refused):
            ph.get_token(self.acct, PERIOD)                      # ask for a second token
        self.assertEqual(len(self.store.submissions), 1)

    def test_double_redemption_refused(self):
        ph = self._answer()
        credit = ph.credits[0]
        ph.redeem(self.acct)
        with self.assertRaises(ac.Refused):
            self.acct.redeem_credit("member-1", *credit)
        with self.assertRaises(ac.Refused):
            self.acct.redeem_credit("member-2", *credit)         # passing it to someone else
        self.assertEqual(sum(self.acct.points.values()), ac.POINTS_PER_CREDIT)

    def test_forged_or_unsigned_token_refused(self):
        cpub = self.store.credit_public()
        blinded, _ = ac.blind(ac.CREDIT_DOMAIN, secrets.token_bytes(32), cpub)
        tok = secrets.token_bytes(32)
        for sig in (0, 1, secrets.randbelow(self.period_key.n), self.period_key.n + 5):
            with self.assertRaises(ac.Refused):
                self.store.submit(PERIOD, SURVEY, ANSWERS, tok, sig, blinded)
        # a token signed for another period's key, or a wrong period label
        ph = self._answer()
        with self.assertRaises(ac.Refused):
            self.store.submit("2026-W51", SURVEY, ANSWERS, tok, 1, blinded)
        # a forged credit
        with self.assertRaises(ac.Refused):
            self.acct.redeem_credit("member-1", secrets.token_bytes(32), secrets.randbelow(cpub.n))
        # a real credit with a tampered token
        credit, csig = ph.credits[0]
        with self.assertRaises(ac.Refused):
            self.acct.redeem_credit("member-1", bytes([credit[0] ^ 1]) + credit[1:], csig)
        self.assertEqual(self.acct.points, {})

    def test_account_view_has_no_submission_survey_or_answers(self):
        self._answer().redeem(self.acct)
        text = json.dumps(self.acct.view(), default=str)
        for needle in [SURVEY, "survey_id", "submission_id", "sub_"] + list(ANSWERS):
            self.assertFalse(needle in text, "account server view leaks a research field")
        for s in self.store.submissions:
            self.assertFalse(s["submission_id"] in text)

    def test_research_view_has_no_account_label(self):
        self._answer("member-1")
        self._answer("member-2")
        text = json.dumps(self.store.view(), default=str)
        self.assertFalse("member-" in text, "research store view names an account")
        for s in self.store.submissions:
            self.assertFalse(any(k in s for k in ("account", "member", "device")))

    def test_blinded_value_differs_from_token_hash(self):
        ph = ac.Phone("member-1")
        ph.get_token(self.acct, PERIOD)
        tok, sig = ph.tokens[PERIOD]
        h = ac.fdh(ac.TOKEN_DOMAIN + PERIOD.encode(), tok, self.period_key.n)
        self.assertNotEqual(ph.last_blinded, h)
        self.assertNotEqual(ph.last_blinded, sig)

    def test_join_attempt_finds_nothing(self):
        for i in (1, 2, 3):
            self._answer(f"member-{i}").redeem(self.acct)
        j = ac.try_join(self.acct, self.store, self.acct.period_public(PERIOD))
        self.assertEqual((j["token_matches"], j["credit_matches"]), (0, 0))
        self.assertEqual(j["pairings_that_fit"], j["pairings_tested"])  # every pairing fits equally


if __name__ == "__main__":
    unittest.main()
