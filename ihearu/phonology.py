"""Sounds, how alike two sounds are, and the sound patterns young children commonly use.

Words are written as IPA phone tokens separated by spaces. Syllables are separated by "." and the
stressed syllable's first phone carries "ˈ", for example banana = "b ə . ˈn æ . n ə".

The sound patterns are the common phonological processes in children's speech (ASHA Practice Portal,
"Speech Sound Disorders: Articulation and Phonology"). IHearU uses them only to *describe* how one
child tends to change sounds, so that new words can be guessed. It never compares a child with age
norms and never assesses or diagnoses anything.
"""
from __future__ import annotations

import random

STRESS = "ˈ"
VOWELS = {"i", "ɪ", "e", "ɛ", "æ", "ɑ", "ɔ", "o", "ʊ", "u", "ʌ", "ə", "ɚ", "ɝ", "aɪ", "aʊ", "ɔɪ"}

# consonant features: (place, manner, voiced)
CONS = {
    "p": ("lab", "stop", 0), "b": ("lab", "stop", 1), "m": ("lab", "nasal", 1), "w": ("lab", "glide", 1),
    "f": ("labdent", "fric", 0), "v": ("labdent", "fric", 1),
    "θ": ("dent", "fric", 0), "ð": ("dent", "fric", 1),
    "t": ("alv", "stop", 0), "d": ("alv", "stop", 1), "n": ("alv", "nasal", 1), "s": ("alv", "fric", 0),
    "z": ("alv", "fric", 1), "l": ("alv", "liquid", 1), "r": ("postalv", "liquid", 1),
    "ʃ": ("postalv", "fric", 0), "ʒ": ("postalv", "fric", 1), "tʃ": ("postalv", "affric", 0), "dʒ": ("postalv", "affric", 1),
    "j": ("pal", "glide", 1), "k": ("vel", "stop", 0), "g": ("vel", "stop", 1), "ŋ": ("vel", "nasal", 1),
    "h": ("glot", "fric", 0),
}
PLACE_ORDER = {"lab": 0, "labdent": 1, "dent": 2, "alv": 3, "postalv": 4, "pal": 5, "vel": 6, "glot": 7}
MANNER_GROUP = {"stop": 0, "affric": 1, "fric": 2, "nasal": 3, "liquid": 4, "glide": 5}
# vowel features: (height 0 low .. 3 high, backness 0 front .. 2 back, rounded)
VOW = {
    "i": (3, 0, 0), "ɪ": (2.6, 0.3, 0), "e": (2, 0, 0), "ɛ": (1.5, 0, 0), "æ": (0.7, 0, 0), "ɑ": (0, 2, 0),
    "ɔ": (1, 2, 1), "o": (2, 2, 1), "ʊ": (2.6, 1.7, 1), "u": (3, 2, 1), "ʌ": (1, 1.5, 0), "ə": (1.5, 1, 0),
    "ɚ": (1.5, 1, 0), "ɝ": (1.5, 1, 0), "aɪ": (0.5, 1, 0), "aʊ": (0.5, 1.5, 1), "ɔɪ": (1, 1.5, 1),
}

PROCESSES = {
    "WSD": "weak syllable deletion: leaves out an unstressed syllable before the stressed one (banana -> nana)",
    "REDUP": "reduplication: repeats the first syllable (bottle -> baba)",
    "CR": "cluster reduction: says one consonant where two are together (spoon -> poon, milk -> mik)",
    "FCD": "final consonant deletion: leaves off the last consonant (dog -> daw)",
    "STOP": "stopping: says a stop for a hissing or buzzing sound (sun -> tun, fish -> pish)",
    "FRONT": "fronting: says t, d or n for k, g or ng (cup -> tup, go -> do)",
    "GLIDE": "gliding: says w for r or l at the start of a syllable (rain -> wain, light -> wight)",
    "PVV": "prevocalic voicing: says b, d, g for p, t, k at the start of a word (pea -> bea)",
    "HARM": "consonant harmony: makes the first consonant match a later one (dog -> gog)",
}
ORDER = ["WSD", "REDUP", "CR", "FCD", "STOP", "FRONT", "GLIDE", "PVV", "HARM"]


def is_vowel(p):
    return p in VOWELS


def parse(ipa: str):
    """'b ə . ˈn æ . n ə' -> [{'phones': [...], 'stress': bool}, ...]"""
    sylls, cur, stress = [], [], False
    for tok in ipa.split():
        if tok == ".":
            if cur:
                sylls.append({"phones": cur, "stress": stress})
            cur, stress = [], False
            continue
        if tok.startswith(STRESS):
            stress, tok = True, tok[len(STRESS):]
        if tok:
            cur.append(tok)
    if cur:
        sylls.append({"phones": cur, "stress": stress})
    if sylls and not any(s["stress"] for s in sylls):
        sylls[0]["stress"] = True
    return sylls


def render(sylls):
    out = []
    for i, s in enumerate(sylls):
        if i:
            out.append(".")
        ph = list(s["phones"])
        if s["stress"] and ph:
            ph[0] = STRESS + ph[0]
        out.extend(ph)
    return " ".join(out)


def flat(form) -> list:
    """Phones only, from an IPA string or a syllable list."""
    if isinstance(form, str):
        return [t.lstrip(STRESS) for t in form.split() if t != "." and t.lstrip(STRESS)]
    return [p for s in form for p in s["phones"]]


def pretty(form) -> str:
    """Compact display, e.g. 'bɑbɑ'."""
    return "".join(flat(form))


def _split(syl):
    ph = syl["phones"]
    v = [i for i, p in enumerate(ph) if is_vowel(p)]
    if not v:
        return ph, [], []
    return ph[:v[0]], ph[v[0]:v[-1] + 1], ph[v[-1] + 1:]


def _join(on, nu, co, stress):
    return {"phones": list(on) + list(nu) + list(co), "stress": stress}


STOP_MAP = {"f": "p", "v": "b", "s": "t", "z": "d", "θ": "t", "ð": "d", "ʃ": "t", "ʒ": "d", "tʃ": "t", "dʒ": "d"}
FRONT_MAP = {"k": "t", "g": "d", "ŋ": "n"}
LIQ_GLIDE = {"l", "r", "w", "j"}


def apply_process(name, sylls):
    s = [dict(phones=list(x["phones"]), stress=x["stress"]) for x in sylls]
    if name == "WSD":
        if len(s) >= 2:
            first_stress = next((i for i, x in enumerate(s) if x["stress"]), 0)
            if first_stress > 0:
                s = s[first_stress:]
    elif name == "REDUP":
        if len(s) >= 2 and s[0]["stress"]:
            on, nu, _ = _split(s[0])
            if on and nu:
                cv = list(on[:1]) + list(nu[:1])
                s = [{"phones": cv, "stress": True}, {"phones": list(cv), "stress": False}]
    elif name == "CR":
        out = []
        for x in s:
            on, nu, co = _split(x)
            if len(on) >= 2:
                if on[0] == "s":
                    on = [c for c in on[1:] if c not in LIQ_GLIDE][:1] or on[1:2]
                else:
                    on = [c for c in on if c not in LIQ_GLIDE][:1] or on[:1]
            if len(co) >= 2:
                stops = [c for c in co if c in CONS and CONS[c][1] in ("stop", "affric")]
                co = stops[:1] or co[:1]
            out.append(_join(on, nu, co, x["stress"]))
        s = out
    elif name == "FCD":
        on, nu, co = _split(s[-1])
        if co and nu:
            s[-1] = _join(on, nu, [], s[-1]["stress"])
    elif name == "STOP":
        for x in s:
            x["phones"] = [STOP_MAP.get(p, p) for p in x["phones"]]
    elif name == "FRONT":
        for x in s:
            x["phones"] = [FRONT_MAP.get(p, p) for p in x["phones"]]
    elif name == "GLIDE":
        out = []
        for x in s:
            on, nu, co = _split(x)
            on = ["w" if c in ("r", "l") else c for c in on]
            out.append(_join(on, nu, co, x["stress"]))
        s = out
    elif name == "PVV":
        ph = s[0]["phones"]
        if ph and ph[0] in ("p", "t", "k"):
            ph[0] = {"p": "b", "t": "d", "k": "g"}[ph[0]]
    elif name == "HARM":
        allp = flat(s)
        if any(p in ("k", "g") for p in allp[1:]):
            ph = s[0]["phones"]
            if ph and ph[0] in ("t", "d"):
                ph[0] = {"t": "k", "d": "g"}[ph[0]]
    return s


def apply_processes(names, sylls):
    for n in ORDER:
        if n in names:
            sylls = apply_process(n, sylls)
    return sylls


# ----- distance -------------------------------------------------------------------------
def sub_cost(a, b):
    if a == b:
        return 0.0
    va, vb = is_vowel(a), is_vowel(b)
    if va != vb:
        return 1.0
    if va:
        (h1, b1, r1), (h2, b2, r2) = VOW.get(a, (1.5, 1, 0)), VOW.get(b, (1.5, 1, 0))
        return min(1.0, 0.12 + 0.12 * abs(h1 - h2) + 0.12 * abs(b1 - b2) + 0.1 * abs(r1 - r2))
    if a not in CONS or b not in CONS:
        return 1.0
    (p1, m1, v1), (p2, m2, v2) = CONS[a], CONS[b]
    c = 0.15
    c += 0.08 * abs(PLACE_ORDER[p1] - PLACE_ORDER[p2])
    c += 0.12 * abs(MANNER_GROUP[m1] - MANNER_GROUP[m2])
    c += 0.12 * (v1 != v2)
    return min(1.0, c)


def indel_cost(p):
    return 0.7 if is_vowel(p) else 0.8


def distance(a, b) -> float:
    """Feature-weighted edit distance between two phone lists, normalised to about 0..1."""
    a, b = flat(a) if not isinstance(a, list) else a, flat(b) if not isinstance(b, list) else b
    n, m = len(a), len(b)
    d = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        d[i][0] = d[i - 1][0] + indel_cost(a[i - 1])
    for j in range(1, m + 1):
        d[0][j] = d[0][j - 1] + indel_cost(b[j - 1])
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i][j] = min(d[i - 1][j] + indel_cost(a[i - 1]), d[i][j - 1] + indel_cost(b[j - 1]),
                          d[i - 1][j - 1] + sub_cost(a[i - 1], b[j - 1]))
    return round(d[n][m] / max(n, m, 1), 4)


def nearest_other(p, rng: random.Random):
    """A phone that sounds close to p (for simulating transcription errors)."""
    pool = sorted((x for x in (VOWELS if is_vowel(p) else CONS) if x != p), key=lambda x: (sub_cost(p, x), x))
    return rng.choice(pool[:3])


def explains(process, target, child) -> bool:
    """Does applying this one process to the adult form bring it closer to the child's form?"""
    t = parse(target) if isinstance(target, str) else target
    after = apply_process(process, t)
    if flat(after) == flat(t):
        return False
    return distance(flat(after), child) < distance(flat(t), child) - 1e-9


def applicable(process, target) -> bool:
    t = parse(target) if isinstance(target, str) else target
    return flat(apply_process(process, t)) != flat(t)
