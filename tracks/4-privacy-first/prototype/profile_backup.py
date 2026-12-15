#!/usr/bin/env python3
"""Profile answers move to a new phone in a locked box the server can't open (open question 2).

    python tracks/4-privacy-first/prototype/profile_backup.py --demo
    python -m unittest tracks/4-privacy-first/prototype/test_profile_backup.py -v

GREATER-identity.md: profile answers ("Getting to know you": identity, interests, values, how the
member gets around) live only on the phone, so today they are lost when the member changes
phones. This is a working model of the fix the spec sketches: an encrypted backup that the server
stores and cannot read. It does not change the mock API.

THE DESIGN
  * One thing to remember, two keys. The member keeps the handle and secret phrase from
    recovery_phrase.py. The PHONE draws the secret and stretches it (PBKDF2) into two keys:
        sign-in key   sent to the server, which stores only a peppered hash of it
        backup key    never leaves the phone; it locks and opens the box
    Neither key can be worked out from the other, so the server can check a sign-in and still
    can't open the box. This is the one change from recovery_phrase.py as built, where the server
    draws the secret and sees it at recovery: a key made from a secret the server has seen would
    protect nothing from the server.
  * The box. Profile answers are padded to a fixed size (so the box's length doesn't show how
    much was filled in), encrypted, and sealed with a tag, so a changed or swapped box is refused
    instead of opened.
  * The move. On the new phone the member types handle + secret. The phone rebuilds both keys,
    signs in, fetches the box and opens it locally. It then draws a NEW secret, re-locks the box
    under it and replaces both on the server in one step, so the old secret stops working.
  * What the server holds: a hash of the handle, a hash of the sign-in key, and the box. No
    profile field names, no values, no secret, no backup key.

WHAT MOVES, AND WHAT STILL NEVER DOES
  Moves:  profile answers, inside the box, readable only on a phone that has the secret.
  Never:  survey answers. They were sent to the research store without the account, the phone
          keeps no copy, and they are not put in the box.

LIMITS (for the CTO's review list)
  * Forget the secret and the box can't be opened by anyone, QWELL included. That is the point.
  * Someone who has the handle and the secret gets the profile answers too. Before this feature a
    stolen secret gave an account with no profile in it. The member should be told, and the
    backup should be an opt-in.
  * A copy of an OLD box, taken before a rotation, still opens with the OLD secret. Rotation
    protects what is stored now, not copies made earlier (database backups included).
  * The server still sees that a backup exists, its fixed size, and when it changes.
  * Attempt limits on sign-in are recovery_phrase.py's job and are not repeated here.
  * The stored record carries a new field, profile_backup, that field_policy.json doesn't list, so
    privacy_gate holds it until the CTO adds it on purpose (proposals/profile_backup.json).
  * Demo-grade cryptography from the standard library: an HMAC-SHA256 keystream with
    encrypt-then-MAC, written here. Production should use a vetted library (AES-256-GCM or
    XChaCha20-Poly1305) and a memory-hard KDF such as Argon2id.

Standard library only, Python 3.9+. No network calls. Nothing here prints a profile value.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import secrets
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import privacy_gate  # noqa: E402
import recovery_phrase as rp  # noqa: E402

KDF_ROUNDS = rp.PBKDF2_ROUNDS
BOX_VERSION = b"pb1"
PAD_TO = 4096            # every box holds a multiple of this many bytes, so most profiles look alike
MAX_PROFILE = 64 * 1024  # a profile is a few short answers; refuse anything that isn't
DEV_PEPPER = b"dev-only-profile-backup-pepper"


class Refused(Exception):
    """A sign-in or a box that doesn't check out. The message never repeats a secret or a value."""


# --------------------------------------------------------------------------- keys (on the phone)
class Keys:
    """Both keys, made on the phone from the handle and the secret. Only sign_in is ever sent."""

    def __init__(self, handle: str, secret: str, rounds: int = KDF_ROUNDS):
        h, s = rp.normalize(handle, "handle"), rp.normalize(secret, "secret")
        salt = hashlib.sha256(b"QWELL-GREATER profile-backup salt v1|" + h.encode()).digest()
        master = hashlib.pbkdf2_hmac("sha256", s.encode(), salt, rounds)
        self.sign_in = _sub(master, b"sign-in")
        self._backup = _sub(master, b"backup")

    def seal(self, profile: dict) -> bytes:
        return seal(profile, self._backup)

    def open(self, box: bytes) -> dict:
        return open_box(box, self._backup)


def _sub(key: bytes, label: bytes) -> bytes:
    return hmac.new(key, b"QWELL-GREATER profile-backup v1|" + label, hashlib.sha256).digest()


# --------------------------------------------------------------------------- the box (on the phone)
def _keystream(key: bytes, nonce: bytes, n: int) -> bytes:
    out = bytearray()
    block = 0
    while len(out) < n:
        out += hmac.new(key, nonce + block.to_bytes(8, "big"), hashlib.sha256).digest()
        block += 1
    return bytes(out[:n])


def seal(profile: dict, backup_key: bytes) -> bytes:
    """Lock profile answers. Returns version | nonce | ciphertext | tag."""
    plain = json.dumps(profile, sort_keys=True, separators=(",", ":")).encode()
    if len(plain) > MAX_PROFILE:
        raise Refused("profile too large to back up")
    body = len(plain).to_bytes(4, "big") + plain
    body += bytes(-len(body) % PAD_TO)
    nonce = secrets.token_bytes(16)
    ct = bytes(a ^ b for a, b in zip(body, _keystream(_sub(backup_key, b"enc"), nonce, len(body))))
    tag = hmac.new(_sub(backup_key, b"mac"), BOX_VERSION + nonce + ct, hashlib.sha256).digest()
    return BOX_VERSION + nonce + ct + tag


def open_box(box: bytes, backup_key: bytes) -> dict:
    """Check the tag first, then decrypt. A wrong key, a changed box or a cut-off box is refused."""
    v = len(BOX_VERSION)
    if not isinstance(box, bytes) or len(box) < v + 16 + PAD_TO + 32 or box[:v] != BOX_VERSION:
        raise Refused("backup can't be opened")
    nonce, ct, tag = box[v:v + 16], box[v + 16:-32], box[-32:]
    want = hmac.new(_sub(backup_key, b"mac"), BOX_VERSION + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, want):
        raise Refused("backup can't be opened")
    body = bytes(a ^ b for a, b in zip(ct, _keystream(_sub(backup_key, b"enc"), nonce, len(ct))))
    size = int.from_bytes(body[:4], "big")
    if size > len(body) - 4:
        raise Refused("backup can't be opened")
    return json.loads(body[4:4 + size])


# --------------------------------------------------------------------------- the server
class BackupServer:
    """Knows a hashed handle, a hashed sign-in key and a box it can't open. In memory."""

    def __init__(self, pepper: bytes = DEV_PEPPER):
        self._pepper = pepper
        self._accounts = {}   # HMAC(handle) -> {"sign_in_verifier", "profile_backup" (hex or None)}
        self.log = []         # event names only

    def _hkey(self, handle) -> str:
        try:
            h = rp.normalize(handle, "handle")
        except rp.PhraseFormatError:
            h = "\0not-a-handle"
        return hmac.new(self._pepper, b"handle\0" + h.encode(), hashlib.sha256).hexdigest()

    def _verifier(self, sign_in: bytes) -> str:
        return hmac.new(self._pepper, b"sign-in\0" + bytes(sign_in), hashlib.sha256).hexdigest()

    def new_handle(self) -> str:
        """The server draws the handle (as in recovery_phrase.py) and returns only a free one."""
        while True:
            handle = rp.draw_handle()
            key = self._hkey(handle)
            if key not in self._accounts:
                self._accounts[key] = {"sign_in_verifier": None, "profile_backup": None}
                return handle

    def enroll(self, handle: str, sign_in: bytes) -> None:
        """Once, right after new_handle: the phone hands over the sign-in key it made."""
        acct = self._accounts.get(self._hkey(handle))
        if acct is None or acct["sign_in_verifier"] is not None:
            raise Refused("can't enroll")
        acct["sign_in_verifier"] = self._verifier(sign_in)
        self.log.append({"event": "account_enrolled"})

    def _auth(self, handle, sign_in) -> dict:
        acct = self._accounts.get(self._hkey(handle))
        have = acct["sign_in_verifier"] if acct and acct["sign_in_verifier"] else self._verifier(b"\0none")
        if not hmac.compare_digest(have, self._verifier(sign_in)) or acct is None:
            self.log.append({"event": "sign_in_no_match"})
            raise Refused("that handle and secret don't match an account")  # same reply for both
        return acct

    def put_backup(self, handle: str, sign_in: bytes, box: bytes) -> None:
        acct = self._auth(handle, sign_in)
        _check_box_shape(box)
        acct["profile_backup"] = box.hex()
        self.log.append({"event": "backup_stored"})

    def get_backup(self, handle: str, sign_in: bytes) -> bytes | None:
        acct = self._auth(handle, sign_in)
        self.log.append({"event": "backup_fetched"})
        return bytes.fromhex(acct["profile_backup"]) if acct["profile_backup"] else None

    def rotate(self, handle: str, old_sign_in: bytes, new_sign_in: bytes, new_box: bytes | None) -> None:
        """Replace the sign-in key and the box together, so there is never a box the new key can't open."""
        acct = self._auth(handle, old_sign_in)
        if new_box is not None:
            _check_box_shape(new_box)
        acct["sign_in_verifier"] = self._verifier(new_sign_in)
        acct["profile_backup"] = new_box.hex() if new_box is not None else None
        self.log.append({"event": "secret_rotated"})

    def stored(self) -> dict:
        """Everything this server keeps, for the demo and the tests."""
        return json.loads(json.dumps({"accounts": self._accounts, "log": self.log}))


def _check_box_shape(box: bytes) -> None:
    """The server can check only the shape: version, and a whole number of padded blocks."""
    fixed = len(BOX_VERSION) + 16 + 32
    if (not isinstance(box, bytes) or box[:len(BOX_VERSION)] != BOX_VERSION or len(box) <= fixed
            or (len(box) - fixed) % PAD_TO or len(box) > fixed + MAX_PROFILE + PAD_TO):
        raise Refused("backup has the wrong shape")


# --------------------------------------------------------------------------- the phone
class Phone:
    """A member's phone. The secret, the backup key and the profile answers exist only here."""

    def __init__(self, name: str, rounds: int = KDF_ROUNDS):
        self.name, self._rounds = name, rounds
        self.handle = self.secret = None
        self.profile = {}             # local only
        self.surveys_done_here = []   # the mock's marker: stays on this phone, never in the box

    def create_account(self, server: BackupServer) -> tuple:
        """Returns (handle, secret) to show the member once. The secret is drawn here, not on the server."""
        self.handle, self.secret = server.new_handle(), rp.draw_secret()
        server.enroll(self.handle, self._keys().sign_in)
        return self.handle, self.secret

    def _keys(self, secret=None) -> Keys:
        return Keys(self.handle, secret or self.secret, self._rounds)

    def back_up(self, server: BackupServer) -> int:
        """Lock the profile and store the box. Returns the box's size in bytes."""
        keys = self._keys()
        box = keys.seal(self.profile)
        server.put_backup(self.handle, keys.sign_in, box)
        return len(box)

    def restore(self, server: BackupServer, handle: str, secret: str) -> str:
        """On a new phone: sign in, open the box here, then rotate the secret. Returns the new secret
        to show once. Raises Refused and changes nothing if the secret is wrong or the box was changed."""
        old = Keys(handle, secret, self._rounds)
        box = server.get_backup(handle, old.sign_in)
        profile = old.open(box) if box is not None else {}
        new_secret = rp.draw_secret()
        new = Keys(handle, new_secret, self._rounds)
        server.rotate(handle, old.sign_in, new.sign_in, new.seal(profile) if box is not None else None)
        self.handle, self.secret, self.profile = rp.normalize(handle, "handle"), new_secret, profile
        return new_secret


# --------------------------------------------------------------------------- demo
CANARIES = ("PROFILE_CANARY_A", "PROFILE_CANARY_B")   # stand-ins for something private; never a pack marker
DEMO_PROFILE = {"identity": CANARIES[0], "interests": ["hiking", "board games"],
                "values": CANARIES[1], "gets_around": "bus"}


def find_plain(haystack: str, terms) -> list:
    """Terms found in what the server stores, as text, hex or with dashes removed."""
    forms = lambda t: {t, t.replace("-", ""), t.replace("-", " "), t.encode().hex()}  # noqa: E731
    return sorted({t for t in terms for f in forms(str(t)) if f and f in haystack})


def gate_view(stored_account: dict) -> privacy_gate.Decision:
    """What privacy_gate says about the record this feature would add to the account store."""
    return privacy_gate.check_record("account_store", {
        "anonymous_id": "anon-DEMO0001", "recovery_verifier": "pbkdf2_sha256$demo",
        "profile_backup": stored_account["profile_backup"]})


def run_demo(rounds: int = KDF_ROUNDS, out=None) -> bool:
    p = lambda *a: print(*a, file=out or sys.stdout)  # noqa: E731
    ok = True

    def check(label: str, passed: bool) -> None:
        nonlocal ok
        ok = ok and passed
        p(f"      [{'PASS' if passed else 'FAIL'}] {label}")

    server = BackupServer()
    a = Phone("phone-a", rounds)
    handle, secret = a.create_account(server)
    a.profile = dict(DEMO_PROFILE)
    a.surveys_done_here.append("wellbeing-short")

    p("1) phone-a: an account, profile answers saved on the phone, and a locked backup")
    p(f"   The phone drew the secret and made two keys from it. Only the sign-in key was sent.")
    size = a.back_up(server)
    p(f"   Profile answers on phone-a: {len(a.profile)} fields ({', '.join(sorted(a.profile))}); values not shown.")
    p(f"   Locked box stored on the server: {size} bytes.")

    p("\n2) What the server holds")
    st = server.stored()
    acct = next(iter(st["accounts"].values()))
    p(f"   account fields: {', '.join(sorted(acct))}")
    p(f"   log events: {', '.join(e['event'] for e in st['log'])}")
    dump = json.dumps(st)
    terms = list(CANARIES) + list(DEMO_PROFILE) + ["hiking", "board games", handle, secret, "wellbeing-short"]
    found = find_plain(dump, terms)
    check(f"searched everything stored for {len(terms)} terms (profile field names and values, the handle, "
          f"the secret): {len(found)} found", not found)
    keys = Keys(handle, secret, rounds)
    check("the sign-in key the server was sent can't open the box",
          _refuses(lambda: open_box(bytes.fromhex(acct["profile_backup"]), keys.sign_in)))
    d = gate_view(acct)
    p(f"   privacy_gate on the new account-store record: {d.decision.upper()} ({d.message})")
    check("the gate holds the new field until the CTO adds it to the policy on purpose", not d.ok)

    p("\n3) phone-b: handle + secret bring the profile answers back")
    b = Phone("phone-b", rounds)
    new_secret = b.restore(server, handle, secret)
    check(f"phone-b has the same {len(b.profile)} profile fields as phone-a, opened on the phone",
          b.profile == a.profile)
    check("the 'survey done' marker stayed on phone-a; no survey answer was ever in the box",
          b.surveys_done_here == [] and "wellbeing-short" not in json.dumps(b.profile))
    p("   A new secret was drawn on phone-b and shown once. The box was re-locked under it.")

    p("\n4) The old secret after the move")
    check("the old secret no longer signs in",
          _refuses(lambda: server.get_backup(handle, keys.sign_in)))
    new_box = bytes.fromhex(next(iter(server.stored()["accounts"].values()))["profile_backup"])
    check("the old secret can't open the box the server holds now", _refuses(lambda: keys.open(new_box)))
    check("the new secret opens it", Keys(handle, new_secret, rounds).open(new_box) == a.profile)

    p("\n5) Wrong secret, unknown handle, and a changed box")
    wrong = Keys(handle, rp.draw_secret(), rounds)
    check("a wrong secret is refused at sign-in", _refuses(lambda: server.get_backup(handle, wrong.sign_in)))
    nobody = server_reply(lambda: server.get_backup(rp.draw_handle(), wrong.sign_in))
    check("an unknown handle gets the same reply as a wrong secret",
          nobody == server_reply(lambda: server.get_backup(handle, wrong.sign_in)))
    flipped = bytearray(new_box)
    flipped[40] ^= 1
    check("a box changed by one bit is refused, not opened",
          _refuses(lambda: Keys(handle, new_secret, rounds).open(bytes(flipped))))

    p("\n6) The box's size says little")
    small = len(seal({"gets_around": "bus"}, keys._backup))
    check(f"a 1-field profile and this {len(a.profile)}-field profile make the same size box ({small} bytes)",
          small == size)

    p("\n7) Limits, stated plainly")
    for line in ("Forget the secret and nobody can open the box, QWELL included.",
                 "Whoever has the handle and the secret gets the profile answers too: tell the member, make it opt-in.",
                 "A copy of an old box still opens with the old secret; rotation protects what is stored now.",
                 "The gate holds profile_backup until the CTO adds it to field_policy.json on purpose.",
                 "Demo-grade cryptography. Production: a vetted library (AES-256-GCM) and Argon2id."):
        p(f"   - {line}")
    p(f"\nRESULT: {'PASS' if ok else 'FAIL'}")
    return ok


def _refuses(fn) -> bool:
    try:
        fn()
    except Refused:
        return True
    return False


def server_reply(fn) -> str:
    try:
        fn()
    except Refused as e:
        return str(e)
    return "accepted"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--demo", action="store_true", help="run the plain walkthrough")
    ap.add_argument("--rounds", type=int, default=KDF_ROUNDS, help="PBKDF2 rounds (default 600000)")
    a = ap.parse_args(argv)
    if not a.demo:
        ap.print_help()
        return 0
    return 0 if run_demo(a.rounds) else 1


if __name__ == "__main__":
    sys.exit(main())
