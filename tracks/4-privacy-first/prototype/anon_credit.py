"""Unlinkable research tokens with RSA blind signatures (demo-grade, standard library only).

    python tracks/4-privacy-first/prototype/anon_credit.py --demo
    python -m unittest tracks/4-privacy-first/prototype/test_anon_credit.py -v

Answers two open items from GREATER-identity.md and the track brief:

  1. Counting people, not records (open question #5). Once per period the account server
     blind-signs a "may answer once" token for each signed-in member and records only that it
     issued one to that account. The phone unblinds the signature and spends the token with its
     survey. The research store checks the signature and keeps a hash of every spent token, so a
     second use is refused: one record per member per period, and the store never learns whose.
  2. Points without telling the account which survey. When the research store accepts a
     submission it blind-signs a "credit" token the phone blinded beforehand. Later the phone
     unblinds it and redeems it at the account server, which checks it, refuses a double spend,
     and pays points. One credit key covers every survey, so a credit doesn't name the survey.
     The account server learns "earned one research credit", which is the spec's rule: the
     server may know THAT a step was finished, never WHAT was answered.

Each period has its own issuance key, so a token saved from one period can't be spent in the next.

Demo-grade: textbook RSA blind signatures over a full-domain-hash style SHA-256 expansion, with
our own key generation. It shows the protocol; it is not a vetted implementation (no constant-time
arithmetic, no RSA-PSS encoding, no key-commitment checks). Production should use a vetted library
for RFC 9474 RSA blind signatures, or Privacy Pass.
"""
from __future__ import annotations

import argparse
import hashlib
import math
import secrets
import sys

E = 65537
POINTS_PER_CREDIT = 10
TOKEN_DOMAIN = b"QWELL-GREATER research-token v1|"
CREDIT_DOMAIN = b"QWELL-GREATER research-credit v1|"

_SMALL_PRIMES = [p for p in range(3, 2000) if all(p % q for q in range(2, int(p ** 0.5) + 1))]


# --- RSA ---------------------------------------------------------------------------------------

def _is_probable_prime(n: int, rounds: int = 40) -> bool:
    """Miller-Rabin with random bases."""
    if n < 2:
        return False
    for p in _SMALL_PRIMES:
        if n % p == 0:
            return n == p
    d, s = n - 1, 0
    while d % 2 == 0:
        d //= 2
        s += 1
    for _ in range(rounds):
        a = 2 + secrets.randbelow(n - 3)
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _random_prime(bits: int) -> int:
    while True:
        # top two bits set so p*q has exactly 2*bits bits; odd
        c = secrets.randbits(bits) | (0b11 << (bits - 2)) | 1
        if (c - 1) % E and _is_probable_prime(c):
            return c


class RSAKey:
    """A private RSA key. `.public()` gives what other parties may hold."""

    def __init__(self, bits: int = 2048):
        half = bits // 2
        while True:
            p, q = _random_prime(half), _random_prime(half)
            if p != q:
                break
        self.n = p * q
        self.e = E
        self.d = pow(E, -1, math.lcm(p - 1, q - 1)) if hasattr(math, "lcm") else \
            pow(E, -1, (p - 1) * (q - 1) // math.gcd(p - 1, q - 1))
        self.bits = self.n.bit_length()

    def public(self) -> "PublicKey":
        return PublicKey(self.n, self.e)

    def sign_blinded(self, blinded: int) -> int:
        if not 0 < blinded < self.n:
            raise ValueError("blinded value out of range")
        return pow(blinded, self.d, self.n)


class PublicKey:
    def __init__(self, n: int, e: int):
        self.n, self.e = n, e

    def verify(self, domain: bytes, token: bytes, sig: int) -> bool:
        return isinstance(sig, int) and 0 < sig < self.n and pow(sig, self.e, self.n) == fdh(domain, token, self.n)


def fdh(domain: bytes, msg: bytes, n: int) -> int:
    """SHA-256 expanded past the modulus length, reduced mod n (full-domain-hash style; demo-grade)."""
    need = (n.bit_length() + 7) // 8 + 16
    out, ctr = b"", 0
    while len(out) < need:
        out += hashlib.sha256(domain + ctr.to_bytes(4, "big") + msg).digest()
        ctr += 1
    return int.from_bytes(out[:need], "big") % n


def blind(domain: bytes, token: bytes, pub: PublicKey) -> tuple[int, int]:
    """Returns (blinded, r). blinded = H(token) * r^e mod n."""
    while True:
        r = 2 + secrets.randbelow(pub.n - 3)
        if math.gcd(r, pub.n) == 1:
            return fdh(domain, token, pub.n) * pow(r, pub.e, pub.n) % pub.n, r


def unblind(blind_sig: int, r: int, pub: PublicKey) -> int:
    return blind_sig * pow(r, -1, pub.n) % pub.n


def _h(token: bytes) -> str:
    return hashlib.sha256(token).hexdigest()


def short(x) -> str:
    """First 8 hex characters of a token, hash or signature."""
    if isinstance(x, int):
        return format(x, "x")[:8]
    if isinstance(x, bytes):
        return x.hex()[:8]
    return str(x)[:8]


# --- Parties -----------------------------------------------------------------------------------

class Refused(Exception):
    pass


class AccountServer:
    """Knows who you are. Issues one research token per account per period; pays points for credits."""

    def __init__(self, credit_pub: PublicKey, bits: int = 2048):
        self.bits = bits
        self.credit_pub = credit_pub
        self._period_keys: dict[str, RSAKey] = {}
        self.issued: dict[str, set[str]] = {}   # account -> every period it was issued a token for
        self.points: dict[str, int] = {}        # account -> points
        self.spent_credits: set[str] = set()    # sha256 of redeemed credit tokens
        # A curious server could keep everything it ever saw. We assume it does, for the join test.
        self.seen_blinded: list[tuple[str, str, int]] = []   # (account, period, blinded token)
        self.seen_redemptions: list[tuple[str, bytes, int]] = []  # (account, credit token, sig)

    def open_period(self, period: str, key: RSAKey | None = None) -> PublicKey:
        if period not in self._period_keys:
            self._period_keys[period] = key or RSAKey(self.bits)
        return self._period_keys[period].public()

    def period_public(self, period: str) -> PublicKey:
        return self._period_keys[period].public()

    def issue_token(self, account: str, period: str, blinded: int) -> int:
        """Called by a signed-in phone. Refuses a second token for the same period."""
        if period not in self._period_keys:
            raise Refused("period not open")
        # Every period is remembered, not just the latest: otherwise asking for W50, then W51,
        # then W50 again would hand out a second W50 token while both periods are open.
        if period in self.issued.get(account, ()):
            raise Refused("already issued a token to this account for this period")
        self.issued.setdefault(account, set()).add(period)
        self.seen_blinded.append((account, period, blinded))
        return self._period_keys[period].sign_blinded(blinded)

    def redeem_credit(self, account: str, credit_token: bytes, sig: int) -> int:
        if not self.credit_pub.verify(CREDIT_DOMAIN, credit_token, sig):
            raise Refused("credit signature not valid")
        h = _h(credit_token)
        if h in self.spent_credits:
            raise Refused("credit already redeemed")
        self.spent_credits.add(h)
        self.seen_redemptions.append((account, credit_token, sig))
        self.points[account] = self.points.get(account, 0) + POINTS_PER_CREDIT
        return self.points[account]

    def view(self) -> dict:
        return {
            "issued_token_for_period": {a: sorted(ps) for a, ps in self.issued.items()},
            "points": dict(self.points),
            "research_credits_redeemed": {a: sum(1 for x, _, _ in self.seen_redemptions if x == a)
                                          for a in self.points},
            "blinded_values_seen": [(a, p, short(b)) for a, p, b in self.seen_blinded],
            "spent_credit_hashes": sorted(short(h) for h in self.spent_credits),
        }


class ResearchStore:
    """Knows answers, never accounts. Accepts one record per valid token; pays a blind credit."""

    def __init__(self, credit_key: RSAKey):
        self._credit_key = credit_key
        self._period_pubs: dict[str, PublicKey] = {}
        self.spent_tokens: dict[str, set[str]] = {}   # period -> sha256 of spent tokens
        self.submissions: list[dict] = []
        self.credits_signed: list[int] = []           # blinded credit values it signed

    def credit_public(self) -> PublicKey:
        return self._credit_key.public()

    def trust_period(self, period: str, pub: PublicKey) -> None:
        self._period_pubs[period] = pub

    def submit(self, period: str, survey_id: str, answers: dict, token: bytes, token_sig: int,
               blinded_credit: int) -> int:
        """Returns a blind signature over the phone's blinded credit. No account is ever passed in."""
        pub = self._period_pubs.get(period)
        if pub is None or not pub.verify(TOKEN_DOMAIN + period.encode(), token, token_sig):
            raise Refused("token not valid for this period")
        spent = self.spent_tokens.setdefault(period, set())
        h = _h(token)
        if h in spent:
            raise Refused("token already spent this period")
        spent.add(h)
        self.submissions.append({"submission_id": "sub_" + secrets.token_hex(6), "period": period,
                                 "survey_id": survey_id, "answers": dict(answers)})
        self.credits_signed.append(blinded_credit)
        return self._credit_key.sign_blinded(blinded_credit)

    def view(self) -> dict:
        return {
            "submissions": [{"submission_id": s["submission_id"], "period": s["period"],
                             "survey_id": s["survey_id"], "answers_held": len(s["answers"])}
                            for s in self.submissions],
            "spent_token_hashes": {p: sorted(short(h) for h in hs) for p, hs in self.spent_tokens.items()},
            "blinded_credits_signed": [short(b) for b in self.credits_signed],
        }


class Phone:
    """The member's phone. Holds tokens, blinding factors and unblinded signatures locally."""

    def __init__(self, account: str):
        self.account = account        # used only when talking to the account server
        self.tokens: dict[str, tuple[bytes, int]] = {}   # period -> (token, sig)
        self.credits: list[tuple[bytes, int]] = []       # unredeemed (credit token, sig)
        self.last_blinded = None      # kept for tests/demo only

    def get_token(self, server: AccountServer, period: str) -> None:
        pub = server.period_public(period)
        token = secrets.token_bytes(32)
        domain = TOKEN_DOMAIN + period.encode()
        blinded, r = blind(domain, token, pub)
        self.last_blinded = blinded
        sig = unblind(server.issue_token(self.account, period, blinded), r, pub)
        if not pub.verify(domain, token, sig):
            raise Refused("server returned a bad signature")
        self.tokens[period] = (token, sig)

    def submit(self, store: ResearchStore, period: str, survey_id: str, answers: dict,
               token: tuple[bytes, int] | None = None) -> None:
        """Spends the period's token. In GREATER this goes through phone_outbox's nightly batch."""
        tok, sig = token or self.tokens[period]
        cpub = store.credit_public()
        credit = secrets.token_bytes(32)
        blinded, r = blind(CREDIT_DOMAIN, credit, cpub)
        csig = unblind(store.submit(period, survey_id, answers, tok, sig, blinded), r, cpub)
        if not cpub.verify(CREDIT_DOMAIN, credit, csig):
            raise Refused("store returned a bad credit signature")
        self.tokens.pop(period, None)
        self.credits.append((credit, csig))

    def redeem(self, server: AccountServer) -> int:
        credit, csig = self.credits.pop(0)
        return server.redeem_credit(self.account, credit, csig)


# --- Demo --------------------------------------------------------------------------------------

def try_join(acct: AccountServer, store: ResearchStore, period_pub: PublicKey) -> dict:
    """Everything both servers kept, pooled. How many records can be tied to an account?"""
    spent = set().union(*store.spent_tokens.values()) if store.spent_tokens else set()
    period_n = period_pub.n
    token_side = set(spent)                                   # sha256 of each spent token
    # every way the account server could turn what it saw into something comparable
    acct_side = set()
    for _, period, b in acct.seen_blinded:
        acct_side |= {format(b, "x"), hashlib.sha256(b.to_bytes((period_n.bit_length() + 7) // 8, "big")).hexdigest()}
    direct_token = len(acct_side & token_side)
    credit_blinded = set(store.credits_signed)
    cn = store.credit_public().n
    direct_credit = sum(1 for _, t, s in acct.seen_redemptions
                        if {s, int.from_bytes(t, "big"), fdh(CREDIT_DOMAIN, t, cn)} & credit_blinded)
    # Stronger attempt: for each (blinded credit, redeemed credit) pair, is there a blinding factor
    # r that explains it? For RSA blind signatures there always is, so every pairing fits equally.
    cpub = store.credit_public()
    fits = total = 0
    for b in store.credits_signed:
        for _, t, s in acct.seen_redemptions:
            total += 1
            r_e = b * pow(fdh(CREDIT_DOMAIN, t, cpub.n), -1, cpub.n) % cpub.n
            blind_sig = store._credit_key.sign_blinded(b)          # what the store sent back
            r = blind_sig * pow(s, -1, cpub.n) % cpub.n
            fits += pow(r, cpub.e, cpub.n) == r_e
    return {"token_matches": direct_token, "credit_matches": direct_credit,
            "pairings_tested": total, "pairings_that_fit": fits}


def demo(bits: int = 2048) -> None:
    p = print
    period = "2026-W50"
    p(f"Generating keys ({bits}-bit RSA, e={E}): one credit key at the research store, "
      f"one issuance key for {period} at the account server ...")
    store = ResearchStore(RSAKey(bits))
    acct = AccountServer(store.credit_public(), bits)
    store.trust_period(period, acct.open_period(period))
    p("Done. Answers below are never printed; tokens and signatures show 8 hex characters.\n")

    p("1. Two members each get a token, answer a survey, and get points")
    phones = [Phone("member-1"), Phone("member-2")]
    surveys = ["wellbeing-short", "belonging-2026"]
    for ph, sv in zip(phones, surveys):
        ph.get_token(acct, period)
        tok, sig = ph.tokens[period]
        p(f"   {ph.account}: blinded {short(ph.last_blinded)} -> signed; phone holds token "
          f"{short(tok)} sig {short(sig)}")
    spent_copy = phones[0].tokens[period]   # kept only so step 4 can try a replay
    for ph, sv in zip(phones, surveys):
        ph.submit(store, period, sv, {"q1": 3, "q2": 2, "q3": 4})
        p(f"   a phone spends its token at the research store (no sign-in): accepted, blind credit returned")
    for ph in phones:
        p(f"   {ph.account} redeems its credit at the account server: points = {ph.redeem(acct)}")

    p("\n2. What each server knows")
    av = acct.view()
    p("   Account server:")
    for k, v in av.items():
        p(f"     {k}: {v}")
    rv = store.view()
    p("   Research store:")
    for k, v in rv.items():
        p(f"     {k}: {v}")
    p("   The account server has no survey id, submission id or answers. The store has no account.")

    p("\n3. A join attempt: pool everything both servers kept")
    j = try_join(acct, store, acct.period_public(period))
    p(f"   issuance records (blinded) vs spent tokens: {j['token_matches']} matches")
    p(f"   redemption records vs credits the store signed: {j['credit_matches']} matches")
    p(f"   solving for a blinding factor across every pairing: {j['pairings_that_fit']} of "
      f"{j['pairings_tested']} pairings fit, so every pairing is equally possible and none is singled out")
    p("   (a blinded value is H(token) * r^e with a fresh random r, so it is statistically "
      "independent of the token the store later sees)")

    p("\n4. member-1 tries to answer twice in one period")
    try:
        phones[0].get_token(acct, period)
        p("   second token issued (unexpected)")
    except Refused as ex:
        p(f"   account server refuses a second token: {ex}")
    try:
        replay_token(store, period, spent_copy)
        p("   replayed token accepted (unexpected)")
    except Refused as ex:
        p(f"   research store refuses a replay of the token already spent: {ex}")
    p(f"   records for {period}: {len(store.submissions)}, one per member who answered")

    p("\n5. member-2 tries to redeem the same credit twice")
    try:
        acct.redeem_credit("member-2", *_last_redeemed(acct, "member-2"))
        p("   paid twice (unexpected)")
    except Refused as ex:
        p(f"   refused: {ex}; member-2 still has {acct.points['member-2']} points")

    p("\n6. Limits, stated honestly")
    p("   - Timing: spending a token right after it is issued links the two by time. Spend it")
    p("     through the phone outbox's nightly batch (phone_outbox.py), not at once.")
    p("   - It counts people per period, not forever: a member answers once per period.")
    p("   - The account server learns 'earned a research credit this period'. That matches the")
    p("     spec's rule that the server may know THAT a step was finished, never WHAT was answered.")
    p("   - Network logs (IP address) can still link requests; that needs the planned relay.")
    p("   - Demo-grade code. Production should use a vetted library: RFC 9474 RSA blind")
    p("     signatures, or Privacy Pass.")


def replay_token(store: ResearchStore, period: str, spent: tuple[bytes, int]) -> None:
    """Submit again with a token that was already spent (fresh credit, same token)."""
    tok, sig = spent
    blinded, _ = blind(CREDIT_DOMAIN, secrets.token_bytes(32), store.credit_public())
    store.submit(period, "wellbeing-short", {"q1": 1}, tok, sig, blinded)


def _last_redeemed(acct: AccountServer, account: str) -> tuple[bytes, int]:
    for a, t, s in reversed(acct.seen_redemptions):
        if a == account:
            return t, s
    raise KeyError(account)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--demo", action="store_true", help="run the plain walkthrough")
    ap.add_argument("--bits", type=int, default=2048, help="RSA modulus size (default 2048)")
    a = ap.parse_args(argv)
    if not a.demo:
        ap.print_help()
        return 0
    demo(a.bits)
    return 0


if __name__ == "__main__":
    sys.exit(main())
