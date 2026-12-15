"""Make an invented child, a starter glossary, a week of recorded moments, and a hidden answer key.

    python tools/make_synthetic_child.py OUT_DIR [--seed 7]

Writes:
  OUT_DIR/family/          what IHearU reads: words.json (the family's word list), glossary_seed.json (meanings
                           the parent already confirmed), moments.jsonl (a week of recorded moments, meanings unknown)
  OUT_DIR/answer_key.json  the truth: what each moment meant, the child's real sound patterns. Keep it OUT of any
                           folder the agent can read.

Nothing here is a real child. "Kit" is invented. Each word's child form is made by applying common sound patterns
(see ihearu/phonology.py) with fixed probabilities, plus a few made-up pet words, and then a little "transcription
noise" is added to each moment, the way a speech-to-sound recogniser would mishear. About one moment in ten is babble
with no meaning, which the right answer is "I don't know".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ihearu import lexicon, phonology as P  # noqa: E402

PROFILE = {  # how often Kit uses each pattern (the truth the pattern notes are scored against)
    "FCD": 0.85, "FRONT": 0.9, "CR": 0.95, "GLIDE": 0.9, "WSD": 0.8, "STOP": 0.6, "PVV": 0.3, "REDUP": 0.15,
}
PET_WORDS = {  # word-specific forms no rule predicts, as real children have
    "blanket": "ˈb æ . n i", "water": "ˈw ɑ . w ɑ", "grandma": "ˈm æ . m æ", "teddy": "ˈd ɛ . d ɛ", "bubbles": "ˈb ʌ . b ʌ",
}
TIMES = {"meal": ["07:45", "12:10", "17:50"], "bath": ["19:05"], "bedtime": ["19:40", "20:05"], "play": ["09:30", "15:20"],
         "outside": ["10:40", "16:15"], "dressing": ["07:20"], "car": ["08:40", "13:30"]}
GENERIC = {
    "meal": ["What do you want?", "Are you still hungry?", "What's that?", "Tell me what you need."],
    "bath": ["What do you want in the bath?", "What's that?", "Are you ready?"],
    "bedtime": ["What do you need for bed?", "What's wrong?", "Which one?"],
    "play": ["What do you want to play with?", "What's that?", "Show me."],
    "outside": ["What do you see?", "Where do you want to go?", "What's that?"],
    "dressing": ["What do we put on next?", "What do you need?"],
    "car": ["What do you see?", "What do you want?", "Where are we going?"],
}


def h(*parts):
    return int(hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest(), 16)


def child_form(word, ipa, seed):
    if word in PET_WORDS:
        return PET_WORDS[word], ["PET"]
    rng = random.Random(h(seed, "form", word))
    used = [p for p in P.ORDER if p in PROFILE and rng.random() < PROFILE[p]]
    if "REDUP" in used and "WSD" in used:
        used.remove("REDUP")
    form = P.apply_processes(set(used), P.parse(ipa))
    if not P.flat(form):
        form = P.parse(ipa)
    return P.render(form), used


def noisy(form, rng, rate_sub=0.14, rate_del=0.05, rate_ins=0.03):
    """Simulate a speech-to-sound recogniser mishearing a child: swaps for similar sounds, drops and extras.
    Phone recognisers make far more errors on young children's home recordings than this; see the README."""
    out = []
    for p in P.flat(form):
        r = rng.random()
        if r < rate_del and len(P.flat(form)) > 2:
            continue
        out.append(P.nearest_other(p, rng) if r < rate_del + rate_sub else p)
        if rng.random() < rate_ins:
            out.append(rng.choice(["ə", "h", "n", "m"]))
    return " ".join(out)


def occurrence_form(word, ipa, base, used, rng):
    """Children are not perfectly consistent: about a third of the time a pattern is or isn't applied."""
    if word in PET_WORDS or rng.random() > 0.35:
        return base
    flip = rng.choice([p for p in PROFILE])
    alt = set(used) ^ {flip}
    form = P.apply_processes(alt, P.parse(ipa))
    return P.render(form) if P.flat(form) else base


def babble(rng):
    """Repetitive or variegated babbling with no meaning: 3 to 5 syllables."""
    cons, vows = ["b", "d", "m", "n", "g", "w", "j"], ["ɑ", "ə", "i", "u", "æ", "ɛ"]
    if rng.random() < 0.6:
        cv = rng.choice(cons) + " " + rng.choice(vows)
        return " ".join([cv] * rng.choice([3, 4, 5]))
    return " ".join(rng.choice(cons) + " " + rng.choice(vows) for _ in range(rng.choice([3, 4])))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--per-day", type=int, default=18)
    ap.add_argument("--seed-glossary", type=int, default=20)
    a = ap.parse_args(argv)
    rng = random.Random(a.seed)
    out = Path(a.out)
    fam = out / "family"
    fam.mkdir(parents=True, exist_ok=True)

    words = lexicon.as_dicts()
    known = [w for w in words if h(a.seed, "knows", w["word"]) % 100 < 65]  # Kit uses about two thirds of the list
    forms = {}
    for w in known:
        f, used = child_form(w["word"], w["ipa"], a.seed)
        forms[w["word"]] = {"form": f, "patterns": used}
    rng.shuffle(known)
    seed_words = known[:a.seed_glossary]
    seed_set = {w["word"] for w in seed_words}

    glossary = []
    for w in seed_words:
        act = next((c for c in w["contexts"] if c in lexicon.ACTIVITIES), "play")
        glossary.append({"child_form": forms[w["word"]]["form"], "meaning": w["word"], "category": w["category"],
                         "context": f"usually at {act}", "confirmed_by": "parent", "how": "seed glossary (synthetic)"})

    moments, key = [], {}
    n = 0
    by_act = {act: [w for w in known if act in w["contexts"] or "any" in w["contexts"]] for act in lexicon.ACTIVITIES}
    for day in range(1, a.days + 1):
        slots = []
        for _ in range(a.per_day):
            act = rng.choice(lexicon.ACTIVITIES)
            hh, mm = map(int, rng.choice(TIMES[act]).split(":"))
            mm += rng.randint(0, 35)
            slots.append((f"{hh + mm // 60:02d}:{mm % 60:02d}", act))
        slots.sort()
        for time, act in slots:
            n += 1
            mid = f"M-{n:04d}"
            r = rng.random()
            if r < 0.10 or not by_act[act]:
                said, truth, kind, adult = babble(rng), None, "babble", rng.choice(GENERIC[act])
                spoken = said
            else:
                pool = by_act[act]
                in_gloss = [w for w in pool if w["word"] in seed_set]
                new = [w for w in pool if w["word"] not in seed_set]
                if r < 0.55 and in_gloss:
                    w, kind = rng.choice(in_gloss), "in-glossary"
                else:
                    w, kind = rng.choice(new or in_gloss), "new-word" if new else "in-glossary"
                truth = w["word"]
                w_ipa = w["ipa"]
                base = occurrence_form(truth, w_ipa, forms[truth]["form"], forms[truth]["patterns"], rng)
                said = noisy(base, rng)
                spoken = P.render(P.parse(base))
                if rng.random() < 0.4:  # a choice question that hints at the answer
                    other = rng.choice([x for x in pool if x["word"] != truth] or pool)["word"]
                    pair = [truth, other]
                    rng.shuffle(pair)
                    adult = f"Do you want the {pair[0]} or the {pair[1]}?" if w["category"] in ("food", "play", "bath", "bedtime", "clothes") \
                        else f"Is it {pair[0]} or {pair[1]}?"
                    kind += "+hint"
                else:
                    adult = rng.choice(GENERIC[act])
            moments.append({"id": mid, "day": day, "time": time, "activity": act, "adult_said": adult, "child_said": said})
            key[mid] = {"meaning": truth, "kind": kind, "spoken_form": spoken}

    (fam / "words.json").write_text(json.dumps(words, indent=1, ensure_ascii=False), encoding="utf-8")
    (fam / "glossary_seed.json").write_text(json.dumps(glossary, indent=1, ensure_ascii=False), encoding="utf-8")
    with open(fam / "moments.jsonl", "w", encoding="utf-8") as f:
        for m in moments:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")
    (fam / "README.txt").write_text("Synthetic family data for IHearU. 'Kit' is an invented child; nothing here is a real recording.\n",
                                     encoding="utf-8")
    answer = {"child": "Kit (invented)", "seed": a.seed, "profile": PROFILE, "pet_words": sorted(PET_WORDS),
              "forms": forms, "moments": key}
    (out / "answer_key.json").write_text(json.dumps(answer, indent=1, ensure_ascii=False), encoding="utf-8")
    kinds = {}
    for v in key.values():
        k = v["kind"].split("+")[0]
        kinds[k] = kinds.get(k, 0) + 1
    print(f"Wrote {len(moments)} moments over {a.days} days ({kinds}), {len(glossary)} seed glossary entries, "
          f"{len(words)} words to {fam}, and the answer key to {out / 'answer_key.json'}.")


if __name__ == "__main__":
    main()
