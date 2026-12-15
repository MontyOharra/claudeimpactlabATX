"""A way back in without an email: a random handle plus a secret phrase.

GREATER-identity.md leaves two things open. The six-question username collides when two members give the same
answers, and the December revision falls back to email, a real-world identifier that a member who isn't out may
not be able to risk. This is a self-contained design and working model for a third option. It does not change the
mock API.

    python tracks/4-privacy-first/prototype/recovery_phrase.py --demo

THE DESIGN
  * Two random phrases, nothing from personal answers.
      handle  3 words + a 2-digit number, e.g. maple-river-lantern-42. The lookup key, like a username. It is
              private: it is never shown to other members (the display name does that job).
      secret  5 words from the same list, e.g. ink-salmon-tundra-mellow-quilt. Held only by the member.
  * One wordlist of 564 short, common, neutral English words, embedded below. No identity, sexuality, gender,
    health, religion, politics, places, body parts, given names, slurs or slang that might read as one. No two
    words are one typo apart, so a single typo can never turn one valid word into another. Known homophones and
    British/American spelling pairs were removed. Every generated phrase passes the mock's BLOCKED filter (plus a
    few extra entries) with the words joined with and without dashes, and numbers that carry hate-symbol meaning
    (14, 18, 28, 88) or 69 are never drawn.
  * Entropy, at 564 words: handle 3 x 9.14 + log2(95) = 34.0 bits; secret 5 x 9.14 = 45.7 bits. (At the brief's
    floor of 512 words: 27 + 6.6 bits and 45 bits.) The secret is protected two ways. Online, by the attempt limit
    below: at most one guess per 30 s per handle, so an attacker who knows the handle needs millions of years on
    average. Offline, if the database leaks, by PBKDF2-SHA256 (600,000 rounds, a per-account salt) over an HMAC
    with a server pepper: without the pepper the stolen hashes can't be tested at all, and with it each guess still
    costs 600,000 SHA-256 rounds.
  * No collisions by construction. The server keeps a unique index of HMAC(pepper, normalized handle). The handle
    is never stored in plain form, and two accounts can never share one.
  * Recovery: handle + secret. An unknown handle and a wrong secret get the same reply, cost the same PBKDF2 work
    and share the same backoff rules. On success the secret is rotated and the new one is shown once.
  * Collected: nothing personal. No email, phone number, answers, IP address or device fingerprint.

CHANGES FROM THE BRIEF'S PROPOSAL, AND WHY
  1. The server draws the handle, not the phone. If the phone proposes a handle and the server answers "taken",
     account creation becomes an oracle that says which handles exist, which undoes the generic recovery failure.
     The server draws from its own CSPRNG, retries internally on a hit (counted in `stats`), and only ever returns
     a free handle. Neither design sends anything personal; this one answers no question about other accounts.
  2. The secret is hashed as PBKDF2(HMAC(pepper, secret), salt), not PBKDF2(secret, salt), so a database leak
     without the pepper gives an attacker nothing to test guesses against.
  3. Attempt limits that can't be turned into a lockout. The mock locks an account for 15 minutes after 5 wrong
     codes, so anyone who knows the id can lock the owner out. Here:
       - per handle: after each wrong secret the next try waits 1, 2, 4, 8, 16, then 30 s (the cap). A try made
         during the wait is refused, is not counted and does not extend the wait. The streak resets after a
         sign-in or an hour with no failures. The owner waits at most 30 s, never 15 minutes, and a signed-in
         phone is never signed out by any of this.
       - per device: a device with more than 10 failures in 24 h waits too (1 s doubling, capped at 60 s). This
         slows one install spraying many handles. The device id is a random install id the client sends, so a
         determined attacker can mint new ones; the per-handle limit is the one that protects a secret.
     Residual risk, stated plainly: an attacker who knows a handle and sends a guess every 30 s can make the
     owner retry. They gain about 2,880 guesses a day against a 45-bit secret, and the owner is told how many
     failed tries happened since their last sign-in, so they can move to a new handle.
  4. Typed words are checked on the phone before anything is sent. A word that isn't on the list can't be right,
     so it is never sent and never costs an attempt; the reply names the word's position and offers the list word
     one edit away ("did you mean"). Errors and logs never repeat a typed phrase or the misspelled word.

WHAT IS LOST IF THE MEMBER FORGETS BOTH (the same limits as the mock's GET /recovery/limits)
  The account can't be recovered. QWELL holds no email or identity to check against, so nobody, including staff
  or an agent, can let the member back in another way. They start a new account; points and history stay with
  the old one. Survey answers were never linked to the account, so nothing about them changes. Forgetting only
  the secret is the same. Forgetting only the handle is the same too: the server can't search by secret.

PRODUCTION NOTES
  * The pepper comes from GREATER_PHRASE_PEPPER here, with a dev default so the demo runs. In production it must
    come from a secret store, never the repo or the database. Rotating it means re-keying each account at its
    next sign-in (keep the old pepper until then).
  * The server sees the handle and secret in memory during a request, as it would a password. At rest it holds
    only the HMAC and the PBKDF2 verifier. The host's request logs can still hold IP addresses (see
    GREATER-identity.md); the app stores none.
  * Open question 2 (moving profile answers): the phone could derive a separate backup key from the secret and
    send the server only a derived sign-in key, so the server could store an encrypted backup it can't read.
    Not built here.

Standard library only, Python 3.9+. No network calls.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import math
import os
import random
import re
import secrets
import sys
import time
import unicodedata

# --------------------------------------------------------------------------- the wordlist
_WORDS = """
acorn agile almond alpaca anchor anvil apple apron arch arrow atlas attic awning axle azure badger bagel
bakery balloon bamboo banjo banner barley barrel basil basket bay beacon bead beetle bench bicycle birch
bison blanket blossom bluff bolt bottle bouncy branch brave breeze bright brisk bristle bronze brook brush
bubble bucket buckle bundle butter button cabin cactus calm camera candle canoe canopy canvas canyon caravan
cargo carp carpet cascade cashew castle cavern celery cello chair chalk chart cheerful cheese chess chimney
chisel cinder circuit citrus clay clock cloud clover coast cobalt cobble cobra cod coffee coin comb comet
compass cookie copper cosmic couch cove crafty crane crater crayon crest cricket crimson crisp crumb crunchy
cup curious cushion dapper daring denim dial ditch dolphin dome domino drawer drift drill drum dune dusk
dusty eager early easel echo eel egret elk ember engine envelope eraser falcon fancy feather fence fern
ferret fiddle field filter finch firefly fish flint fluffy flute foamy fog folder forest fossil fountain
fresh frost frothy fuzzy galaxy garden garlic garnet gear gecko gentle gerbil giraffe glacier glade gleaming
globe glossy glow goat goblet golden goose gourd grain grand granite grassy gravel grove guitar gull gust
hammer hammock hamster handy hawk hearty hedge helium helmet heron hiker hinge hippo hive hollow honest
honey horizon humble hushed hut ibis icy igloo iguana indigo ink inlet island jacket jar jaunty jelly jigsaw
juice jumbo kayak keen kettle kiln kind kite kiwi koala ladder ladle lagoon lake lamb lantern lark laser
lattice leafy lemon lemur lens letter lever lilac lime linen lively lizard llama lobster lofty loom loyal
lucky lunar magnet magpie mango map maple marble marker marsh meadow mellow melody mesa meteor mica mighty
mill minnow mint mirror mitten modest moon mosaic moss moth motor muddy mug nectar newt nifty nimble noble
noodle nook notebook nugget oak oaken oasis ocean octopus onion opal orbit orca orchard owl oyster pancake
panda pantry paper parcel parka parrot pasta pasture path patio pebble pecan pelican pencil pendant penguin
pepper peppy petal piano pickle pillow pine piston pixel pizza planet plank plate plaza plume plush polished
polite pollen poncho pond popcorn porch possum poster potato prairie pretzel prism prompt puddle puffin
pulley pumpkin puzzle python quaint quarry quick quilt quiver rabbit radar radio radish raft rainy raisin
ramp rapid raven ravine ready reef relish rhino ribbon rice ridge ripple river robot rock rocket rodeo
rooftop rugged ruler rustic saddle sage salmon salsa salt sand sapling satchel scarf scarlet scooter seal
sequin shadow sheep shelf shiny ship shore shovel shrimp shrub signal silent silky silo silver sincere
sketch sled sleek sleepy sleeve slipper sloop smooth snail snorkel snow snug sofa soil solar solid sonnet
soup spark sparrow speedy spider spoke sponge spoon springy sprout spruce spry squash squid stamp star
starry statue steady stencil stew stone storm straw stream street string studio sturdy sugar summit sunrise
sunset swan sweater swift switch syrup table tadpole talon tangle tangy teapot tent thimble thread thunder
ticket tidy timber toasty token tomato topaz toucan tower trail trellis tripod trolley trout trowel trusty
tulip tuna tundra tunnel turbine turnip turtle twig twisty umbrella upbeat valley valve vase vessel violin
viper visor vivid volcano wafer waffle wagon wallet walnut walrus warm watch wavy wharf wheat whistle wicker
widget wild windmill window windy wing wintry witty wooden wrench yarn yodel zany zebra zesty zigzag zinc
zipper zippy
"""
WORDLIST = tuple(sorted(set(_WORDS.split())))
WORDSET = frozenset(WORDLIST)
HANDLE_WORDS = 3
SECRET_WORDS = 5
BAD_NUMBERS = frozenset({14, 18, 28, 69, 88})            # hate-symbol numbers, and 69
NUMBERS = tuple(n for n in range(100) if n not in BAD_NUMBERS)

# The mock's BLOCKED list (mock-api/ext/recovery.py), plus a few more. Checked against each generated phrase with
# its words joined with and without dashes, so nothing offensive forms across a word boundary either.
MOCK_BLOCKED = ("FAG", "FGT", "DYK", "TRNY", "TRAP", "SHEM", "KKK", "NAZ", "NGR", "NGA", "KYK", "SPAZ", "CUNT",
                "CNT", "FUK", "FCK", "FUC", "FKN", "STFU", "WTF", "DTF", "CUM", "SEX", "XXX", "TWAT", "SLUT", "WHR",
                "RAPE", "ANAL", "PUSS", "WANK", "JEW", "GAY", "HATE", "H8", "KYS", "DEAD", "GUN", "666", "69", "420")
EXTRA_BLOCKED = ("NIG", "COON", "SPIC", "KIKE", "CHINK", "GOOK", "JAP", "PAKI", "COCK", "DICK", "SHIT", "PISS",
                 "TITS", "HOMO", "DIKE", "QUEER", "TRANS", "LESB", "KILL", "DIE")
BLOCKED = MOCK_BLOCKED + EXTRA_BLOCKED

# --------------------------------------------------------------------------- limits and hashing
PBKDF2_ROUNDS = 600_000          # OWASP's 2023 figure for PBKDF2-HMAC-SHA256
BACKOFF_START = 1.0              # seconds after the first wrong secret for a handle
BACKOFF_CAP = 30.0               # the longest an owner can be made to wait
QUIET_RESET = 3600.0             # an hour with no failures resets a handle's streak
DEVICE_FREE_FAILS = 10           # failures per device per window before the device waits too
DEVICE_WINDOW = 86400.0
DEVICE_CAP = 60.0
PEPPER_ENV = "GREATER_PHRASE_PEPPER"
DEV_PEPPER = b"dev-only-pepper-not-for-production"

HANDLE_MASK = "***-***-***-**"
SECRET_MASK = "***-***-***-***-***"

LIMITS = {
    "with_handle_and_secret": "Your account, points and history come back, and a new secret is shown once.",
    "never_moves": "Survey answers. They were never linked to your account, so there is nothing to move.",
    "without_them": ("QWELL can't restore the account. It holds no email or identity to check you against, so "
                     "nobody, including QWELL staff or a support agent, can let you back in another way."),
    "next_step": ("Start a new account and keep the new handle and secret somewhere safe, such as a password "
                  "manager."),
    "attempt_limit": (f"After a wrong secret the next try waits 1 s, then 2, 4, 8, 16, up to {int(BACKOFF_CAP)} s. "
                      "There is no lockout."),
}


# --------------------------------------------------------------------------- phone side: drawing and typing
def _clean(words, number=None) -> bool:
    """No blocked string inside a word, across a word boundary, or next to the number."""
    if number is not None and number in BAD_NUMBERS:
        return False
    tail = "" if number is None else f"{number:02d}"
    forms = ("".join(words) + tail, "-".join(words) + ("-" + tail if tail else ""))
    return not any(b in f.upper() for f in forms for b in BLOCKED)


def draw_handle(rng=None, counter=None) -> str:
    """3 words and a 2-digit number, redrawn until clean. `counter`, a dict, counts filter rejections."""
    rng = rng or secrets.SystemRandom()
    while True:
        words = [WORDLIST[rng.randrange(len(WORDLIST))] for _ in range(HANDLE_WORDS)]
        number = NUMBERS[rng.randrange(len(NUMBERS))]
        if _clean(words, number):
            return "-".join(words) + f"-{number:02d}"
        if counter is not None:
            counter["filtered"] = counter.get("filtered", 0) + 1


def draw_secret(rng=None) -> str:
    rng = rng or secrets.SystemRandom()
    while True:
        words = [WORDLIST[rng.randrange(len(WORDLIST))] for _ in range(SECRET_WORDS)]
        if _clean(words):
            return "-".join(words)


def _edits1(word: str) -> set:
    """Every string one deletion, insertion, substitution or swap of neighbours away."""
    letters = "abcdefghijklmnopqrstuvwxyz"
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    out = set()
    for a, b in splits:
        if b:
            out.add(a + b[1:])
            for c in letters:
                out.add(a + c + b[1:])
        if len(b) > 1:
            out.add(a + b[1] + b[0] + b[2:])
        for c in letters:
            out.add(a + c + b)
    out.discard(word)
    return out


def suggest(word: str) -> list:
    """List words one edit away from `word` (a list word returns itself). Runs on the phone."""
    w = re.sub(r"[^a-z]", "", unicodedata.normalize("NFKC", str(word)).lower())
    if w in WORDSET:
        return [w]
    return sorted(_edits1(w) & WORDSET)


class PhraseFormatError(ValueError):
    """The typed text can't be a handle or secret. Holds positions and suggestions, never the typed text."""

    def __init__(self, part: str, message: str, problems=None):
        super().__init__(message)
        self.part, self.message, self.problems = part, message, list(problems or [])


def _tokens(text) -> list:
    t = unicodedata.normalize("NFKC", str(text or "")).lower()
    t = re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", t)      # "lantern42" -> "lantern 42"
    return [x for x in re.split(r"[^a-z0-9]+", t) if x]           # spaces, dashes, dots, underscores, em dashes


def normalize(text, kind: str = "secret") -> str:
    """The canonical form, e.g. 'maple-river-lantern-42', or PhraseFormatError. Case, spaces and dashes don't
    matter; word order does. A one-digit number is read as two ('7' -> '07')."""
    if kind not in ("handle", "secret"):
        raise ValueError("kind must be 'handle' or 'secret'")
    toks = _tokens(text)
    if kind == "handle":
        shape_ok = (len(toks) == HANDLE_WORDS + 1 and toks[-1].isdigit() and len(toks[-1]) <= 2
                    and not any(t.isdigit() for t in toks[:-1]))
        if not shape_ok:
            raise PhraseFormatError("handle", "A handle is 3 words and then a 2-digit number, like word-word-word-00.")
        words, tail = toks[:-1], [f"{int(toks[-1]):02d}"]
    else:
        if len(toks) != SECRET_WORDS or any(t.isdigit() for t in toks):
            raise PhraseFormatError("secret", "A secret is 5 words, with no numbers.")
        words, tail = toks, []
    problems = []
    for i, w in enumerate(words, 1):
        if w not in WORDSET:
            problems.append({"position": i, "did_you_mean": suggest(w)})
    if problems:
        parts = []
        for p in problems:
            s = p["did_you_mean"]
            hint = (" Did you mean " + " or ".join(f"'{x}'" for x in s) + "?") if s else ""
            parts.append(f"Word {p['position']} of your {kind} isn't on the word list.{hint}")
        raise PhraseFormatError(kind, " ".join(parts), problems)
    return "-".join(words + tail)


# --------------------------------------------------------------------------- server side
class FakeClock:
    """Scenario seconds for tests and the demo, so nobody actually waits."""

    def __init__(self, start: float = 0.0):
        self.t = float(start)

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += float(seconds)


class PhraseRegistry:
    """The server, in memory. Stores HMACs of handles, PBKDF2 verifiers of secrets and attempt counters. Its
    log holds event names and wait times only: no handle, secret, device id or key."""

    def __init__(self, pepper=None, clock=None, rounds: int = PBKDF2_ROUNDS, rng=None):
        if pepper is None:
            env = os.environ.get(PEPPER_ENV)
            pepper, self.pepper_source = ((env.encode(), "environment") if env else (DEV_PEPPER, "dev default"))
        else:
            self.pepper_source = "argument"
        self._pepper = pepper if isinstance(pepper, bytes) else str(pepper).encode()
        self._clock = clock or time.time
        self._rounds = int(rounds)
        self._rng = rng or secrets.SystemRandom()
        self._accounts = {}        # HMAC(handle) -> {"account_id", "secret_verifier", "failed_since_sign_in"}
        self._handle_limits = {}   # HMAC(handle) -> {"streak", "next_ok", "last_fail"}; kept for unknown handles too
        self._device_limits = {}   # HMAC(device id) -> {"fails": [times], "next_ok"}; never tied to a handle
        self.log = []
        self.stats = {"handle_draws": 0, "taken_redraws": 0}
        self._dummy = self._verifier("not-a-real-secret")    # an unknown handle costs the same work

    # ---- hashing
    def _key(self, label: str, text: str) -> str:
        return hmac.new(self._pepper, f"{label}\0{text}".encode(), hashlib.sha256).hexdigest()

    def _kdf(self, secret_norm: str, salt: bytes, rounds: int) -> bytes:
        peppered = hmac.new(self._pepper, f"secret\0{secret_norm}".encode(), hashlib.sha256).digest()
        return hashlib.pbkdf2_hmac("sha256", peppered, salt, rounds)

    def _verifier(self, secret_norm: str) -> str:
        salt = secrets.token_bytes(16)
        return f"pbkdf2_sha256${self._rounds}${salt.hex()}${self._kdf(secret_norm, salt, self._rounds).hex()}"

    def _verify(self, secret_norm: str, verifier: str) -> bool:
        _, rounds, salt, want = verifier.split("$")
        return hmac.compare_digest(self._kdf(secret_norm, bytes.fromhex(salt), int(rounds)).hex(), want)

    def _log(self, event: str, **safe) -> None:
        self.log.append({"event": event, **safe})

    # ---- accounts
    def new_account(self, rng=None):
        """Draw a secret and a free handle, store only their hashes, and return both once: (handle, secret)."""
        rng = rng or self._rng
        secret = draw_secret(rng)
        while True:
            handle = draw_handle(rng)
            self.stats["handle_draws"] += 1
            key = self._key("handle", handle)
            if key not in self._accounts:
                break
            self.stats["taken_redraws"] += 1        # never told to anyone: the server just draws again
            self._log("handle_taken_redrawn")
        self._accounts[key] = {"account_id": "acct_" + secrets.token_hex(8),
                               "secret_verifier": self._verifier(secret), "failed_since_sign_in": 0}
        self._log("account_created")
        return handle, secret

    # ---- attempt limits
    def _handle_wait(self, key: str, now: float) -> float:
        st = self._handle_limits.get(key)
        if st and now - st["last_fail"] > QUIET_RESET:
            self._handle_limits.pop(key, None)
            return 0.0
        return max(0.0, st["next_ok"] - now) if st else 0.0

    def _device_wait(self, key: str, now: float) -> float:
        st = self._device_limits.get(key)
        if not st:
            return 0.0
        st["fails"] = [t for t in st["fails"] if now - t < DEVICE_WINDOW]
        if not st["fails"]:
            self._device_limits.pop(key, None)
            return 0.0
        return max(0.0, st["next_ok"] - now)

    def _record_failure(self, hkey: str, dkey: str, now: float) -> float:
        st = self._handle_limits.setdefault(hkey, {"streak": 0, "next_ok": now, "last_fail": now})
        st["streak"] += 1
        st["last_fail"] = now
        st["next_ok"] = now + min(BACKOFF_START * 2 ** (st["streak"] - 1), BACKOFF_CAP)
        dv = self._device_limits.setdefault(dkey, {"fails": [], "next_ok": now})
        dv["fails"].append(now)
        over = len(dv["fails"]) - DEVICE_FREE_FAILS
        dv["next_ok"] = now + (min(2 ** (over - 1), DEVICE_CAP) if over > 0 else 0)
        return max(st["next_ok"], dv["next_ok"]) - now

    # ---- recovery
    def recover(self, handle, secret, device) -> dict:
        """Handle + secret from a device. Returns a dict with ok True or False. A wrong secret and an unknown
        handle get the same reply. On success the secret is rotated and the new one is in the reply, once."""
        try:
            h = normalize(handle, "handle")
            s = normalize(secret, "secret")
        except PhraseFormatError as e:   # checked on the phone in practice: never sent, never counted
            return {"ok": False, "error": "check_your_words", "part": e.part, "problems": e.problems,
                    "message": e.message, "attempt_counted": False}
        now = self._clock()
        hkey, dkey = self._key("handle", h), self._key("device", str(device))
        wait = max(self._handle_wait(hkey, now), self._device_wait(dkey, now))
        if wait > 0:
            secs = math.ceil(wait)
            self._log("recovery_wait", retry_after_seconds=secs)
            return {"ok": False, "error": "wait", "retry_after_seconds": secs, "attempt_counted": False,
                    "message": f"Please wait {secs} s, then try again. Nothing was checked."}
        acct = self._accounts.get(hkey)
        ok = self._verify(s, acct["secret_verifier"] if acct else self._dummy) and acct is not None
        if not ok:
            if acct:
                acct["failed_since_sign_in"] += 1
            secs = math.ceil(self._record_failure(hkey, dkey, now))
            self._log("recovery_no_match", retry_after_seconds=secs)
            return {"ok": False, "error": "no_match", "retry_after_seconds": secs, "attempt_counted": True,
                    "message": ("That handle and secret don't match an account. Check each word and its order, "
                                f"then try again in {secs} s.")}
        self._handle_limits.pop(hkey, None)
        failed = acct["failed_since_sign_in"]
        new_secret = draw_secret(self._rng)
        acct.update(secret_verifier=self._verifier(new_secret), failed_since_sign_in=0)
        self._log("recovery_completed")
        note = (f" There were {failed} wrong tries on your handle since you last signed in. If that wasn't you, "
                "you can move to a new handle." if failed else "")
        return {"ok": True, "account_id": acct["account_id"], "new_secret": new_secret, "shown_once": True,
                "failed_attempts_since_last_sign_in": failed,
                "message": "Your old secret no longer works. Keep this new one somewhere safe." + note}

    # ---- what the server holds
    def stored(self) -> dict:
        """Everything this server keeps, for the demo and the tests."""
        return json.loads(json.dumps({"accounts": self._accounts, "handle_limits": self._handle_limits,
                                      "device_limits": self._device_limits, "log": self.log,
                                      "stats": self.stats}))


# --------------------------------------------------------------------------- numbers for the demo
def entropy() -> dict:
    per_word = math.log2(len(WORDLIST))
    return {"words": len(WORDLIST), "bits_per_word": per_word,
            "handle_bits": HANDLE_WORDS * per_word + math.log2(len(NUMBERS)),
            "secret_bits": SECRET_WORDS * per_word,
            "handle_space": len(WORDLIST) ** HANDLE_WORDS * len(NUMBERS),
            "secret_space": len(WORDLIST) ** SECRET_WORDS}


def simulate_draws(n: int = 100_000, seed: int = 2026, pepper: bytes = DEV_PEPPER) -> dict:
    """Draw n handles into one HMAC index, the way new_account does, and count redraws."""
    rng = random.Random(seed)
    index, counter, taken = set(), {}, 0
    for _ in range(n):
        while True:
            key = hmac.new(pepper, f"handle\0{draw_handle(rng, counter)}".encode(), hashlib.sha256).digest()
            if key not in index:
                index.add(key)
                break
            taken += 1
    return {"accounts": n, "taken_redraws": taken, "filtered": counter.get("filtered", 0),
            "expected_taken": n * (n - 1) / 2 / entropy()["handle_space"]}


def comparison_table() -> str:
    rows = [
        ("", "Six-question username", "Email sign-in", "Handle + secret phrase"),
        ("Can't collide", "No: same answers, same name", "Yes: one inbox each", "Yes: unique HMAC index"),
        ("From memory", "Yes: answers about you", "No: needs the inbox", "Yes: 3 words+number, 5 words"),
        ("Collects nothing personal", "No: built from your answers", "No: a real identifier", "Yes: random words only"),
        ("Resists lockout attacks", "Partly: 5 tries/24 h/device", "Yes: no lock (inbox flood)", "Yes: waits max 30 s"),
        ("Server can't read it", "No: name stored, readable", "No: keeps the address", "Yes: HMAC + PBKDF2 at rest"),
        ("If the member forgets it", "Answer the questions again", "New link to the inbox", "Account lost: start anew"),
    ]
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    line = "+".join("-" * (w + 2) for w in widths)
    out = []
    for i, r in enumerate(rows):
        out.append("|".join(f" {c:<{w}} " for c, w in zip(r, widths)))
        if i == 0:
            out.append(line)
    return "\n".join(out)


def _typo(word: str) -> str:
    """Swap two letters in the middle (or drop one): one edit away, and never another list word."""
    for i in range(1, len(word) - 1):
        if word[i] != word[i + 1]:
            return word[:i] + word[i + 1] + word[i] + word[i + 2:]
    return word[:-1]


def _plain_forms(phrase: str) -> list:
    words = phrase.split("-")
    forms = {phrase, " ".join(words), "".join(words)}
    forms |= {f"{a}-{b}" for a, b in zip(words, words[1:])} | {f"{a} {b}" for a, b in zip(words, words[1:])}
    return sorted(forms)


# --------------------------------------------------------------------------- the demo
def run_demo(rounds: int = PBKDF2_ROUNDS, out=None, n_draws: int = 100_000) -> bool:
    out = out or sys.stdout

    def p(*a):
        print(*a, file=out)

    clock = FakeClock()
    reg = PhraseRegistry(clock=clock, rounds=rounds)
    e = entropy()
    issued, devices = [], ["owner-old-phone", "owner-new-phone", "install-attacker-01", "install-member-03"]
    p("Recovery without an email: handle + secret phrase (synthetic, in memory, no network)")
    p(f"Wordlist: {e['words']} words, {e['bits_per_word']:.2f} bits each. Handle: 3 words + a number from "
      f"{len(NUMBERS)} = {e['handle_bits']:.1f} bits. Secret: 5 words = {e['secret_bits']:.1f} bits.")
    p(f"Pepper: {reg.pepper_source}" + (f" ({PEPPER_ENV} not set). In production it comes from a secret store."
                                         if reg.pepper_source == "dev default" else "."))

    p("\n1) Three new accounts. The server draws each handle and checks its own HMAC index.")
    accts = []
    for i in range(3):
        h, s = reg.new_account()
        accts.append([h, s])
        issued += [h, s]
        p(f"   member {i + 1}  handle {h:<30} secret {s}   <- shown once, on that phone only")
    sim = simulate_draws(n_draws)
    p(f"   {sim['accounts']:,} simulated sign-ups: {sim['taken_redraws']} redraws for a taken handle "
      f"({100 * sim['taken_redraws'] / sim['accounts']:.4f}%, expected about {sim['expected_taken']:.2f}), and "
      f"{sim['filtered']:,} draws ({100 * sim['filtered'] / (sim['accounts'] + sim['filtered']):.1f}%) dropped by "
      "the word filter.")
    stuck = PhraseRegistry(clock=clock, rounds=1000)
    hs = [stuck.new_account(random.Random(7))[0] for _ in range(4)]
    p(f"   A stuck random generator (same seed 4 times): {len(set(hs))} different handles, "
      f"{stuck.stats['taken_redraws']} redraws. Two members can't end up with the same handle.")

    p("\n2) Member 1 types from memory on a new phone, with odd spacing and one typo.")
    h1, s1 = accts[0]
    words = s1.split("-")
    bad = _typo(words[2])
    typed_handle = "  ".join(w.capitalize() for w in h1.split("-"))
    typed_secret = " ".join(words[:2] + [bad] + words[3:]).upper()
    r = reg.recover(typed_handle, typed_secret, devices[1])
    p(f"   typed handle {HANDLE_MASK}  typed secret {SECRET_MASK}")
    p(f"   -> {r['error']}: {r['message']}  (attempt counted: {r['attempt_counted']})")
    reply_and_log = json.dumps(r) + json.dumps(reg.log)
    echoed = [x for x in (typed_secret, s1, bad, bad.upper(), typed_handle) if x in reply_and_log]
    p(f"   echo check: the typed phrase and the misspelled word appear in the reply or log: "
      f"{'YES' if echoed else 'no'}")
    r = reg.recover(typed_handle.lower(), " ".join(words), devices[1])
    p(f"   corrected -> ok={r['ok']}. New secret, shown once: {r['new_secret']}")
    issued.append(r["new_secret"])
    old = reg.recover(h1, s1, devices[1])
    p(f"   the old secret now -> {old['error']} (the reply for an unknown handle is identical)")
    accts[0][1] = r["new_secret"]

    p("\n3) Someone who knows member 2's handle guesses secrets.")
    h2, s2 = accts[1]
    guess_rng = random.Random(99)
    waits = []
    for i in range(7):
        if i:
            clock.advance(waits[-1])        # the attacker comes back the moment the wait ends
        r = reg.recover(h2, draw_secret(guess_rng), devices[2])
        waits.append(r["retry_after_seconds"])
    p(f"   7 wrong guesses, each made as soon as allowed -> waits {', '.join(f'{w}s' for w in waits)} (capped)")
    spam = [reg.recover(h2, draw_secret(guess_rng), devices[2]) for _ in range(20)]
    p(f"   20 more guesses during the wait -> {sum(not x['attempt_counted'] for x in spam)} refused, "
      f"none checked, wait not extended (still {spam[-1]['retry_after_seconds']} s)")
    clock.advance(5)
    r = reg.recover(h2, s2, devices[1])
    owner_wait = r["retry_after_seconds"]
    p(f"   the owner arrives 5 s later on a new phone -> asked to wait {owner_wait} s (nothing checked)")
    clock.advance(owner_wait)
    r = reg.recover(h2, s2, devices[1])
    p(f"   after {owner_wait} s -> ok={r['ok']}, told: {r['failed_attempts_since_last_sign_in']} wrong "
      "tries since the last sign-in. New secret shown once.")
    issued.append(r["new_secret"])
    per_day = 86400 / BACKOFF_CAP
    years = e["secret_space"] / 2 / per_day / 365.25
    p(f"   In the mock, 5 wrong codes lock the owner out for 15 minutes. Here the most an attacker gets is one "
      f"guess per {int(BACKOFF_CAP)} s ({per_day:,.0f} a day): about {years / 1e6:,.0f} million years on average "
      "to find a 5-word secret.")

    p("\n4) What the server stores (keys and hashes shortened here; nothing else is kept)")
    st = reg.stored()
    for k, a in st["accounts"].items():
        v = a["secret_verifier"].split("$")
        p(f"   HMAC(handle) {k[:16]}...  account {a['account_id']}  secret pbkdf2_sha256${v[1]}$"
          f"{v[2][:8]}...${v[3][:12]}...  failed_since_sign_in {a['failed_since_sign_in']}")
    p(f"   handle_limits: {len(st['handle_limits'])} entries (HMAC key, streak, times); device_limits: "
      f"{len(st['device_limits'])} (HMAC of an install id, failure times; no handle)")
    p(f"   log events: {', '.join(sorted({x['event'] for x in st['log']}))}")
    dump = json.dumps(st)
    found = [f for ph in issued for f in _plain_forms(ph) if f in dump] + [d for d in devices if d in dump]
    p(f"   plain-text search of everything stored for {len(issued)} handles/secrets and {len(devices)} device ids: "
      f"{len(found)} found")

    p("\n5) Compared")
    for line in comparison_table().splitlines():
        p("   " + line)

    p("\n6) What it collects, and what's lost")
    p("   Collected: nothing personal. No email, phone number, answers, IP address or device fingerprint.")
    p("   " + LIMITS["without_them"])
    p("   " + LIMITS["next_step"])
    passed = not echoed and not found and r["ok"]
    p(f"\nRESULT: {'PASS' if passed else 'FAIL'}")
    return passed


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--demo", action="store_true", help="print the walkthrough")
    ap.add_argument("--rounds", type=int, default=PBKDF2_ROUNDS, help="PBKDF2 rounds (default %(default)s)")
    args = ap.parse_args(argv)
    if not args.demo:
        ap.print_help()
        return 0
    return 0 if run_demo(rounds=args.rounds) else 1


if __name__ == "__main__":
    sys.exit(main())
