"""A scripted stand-in for the local model, to test the harness. It is NOT a measure of PPLX 27B.

It uses simple rules a model would do far better at: take code's closest candidates, prefer a word the adult
just offered as a choice or one that fits the activity, and say "I don't know" when nothing sounds close.

    python tools/mock_agent.py FAMILY_DIR ANSWER_KEY STATE_DIR
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ihearu.evalsuite import evaluate  # noqa: E402
from ihearu.service import Project  # noqa: E402


def decide(m):
    cands = m["candidates"]
    if not cands or cands[0]["distance"] > 0.5:
        return [], True, "nothing in the glossary or word list sounds close"
    offered = set(re.findall(r"the (\w[\w ]*?) or the (\w[\w ]*?)\?|Is it (\w[\w ]*?) or (\w[\w ]*?)\?", m["adult_said_just_before"]))
    offered = {w for t in offered for w in t if w}
    scored = []
    for c in cands[:6]:
        s = c["distance"]
        if c["meaning"] in offered:
            s -= 0.2
        if c.get("usual_at_this_activity"):
            s -= 0.05
        scored.append((s, c))
    scored.sort(key=lambda t: t[0])
    top = [c for _, c in scored[:3]]
    weights = [max(0.05, 1 - s) for s, _ in scored[:3]]
    tot = sum(weights) * 1.15
    out = [{"meaning": c["meaning"], "confidence": round(w / tot, 2),
            "reason": ("offered as a choice; " if c["meaning"] in offered else "") + c["evidence"]} for c, w in zip(top, weights)]
    for i in range(1, len(out)):
        out[i]["confidence"] = min(out[i]["confidence"], out[i - 1]["confidence"])
    return out, False, ""


def run(proj, verbose=True):
    while True:
        batch = proj.pending(6)["moments"]
        if not batch:
            break
        for m in batch:
            sugg, abstain, why = decide(m)
            res = proj.suggest(m["moment_id"], sugg, abstain, why)
            if verbose and res.get("simulated_parent"):
                print(res["simulated_parent"])
    ev = proj.pattern_evidence()
    pats = [{"pattern": p, "in_plain_words": e["what_it_is"], "examples": e["examples"][:2]}
            for p, e in ev.items() if e["applies_to"] >= 3 and (e["share"] or 0) >= 0.5]
    proj.save_notes("Stand-in notes: patterns that explain at least half of the words they could apply to.", pats)
    proj.write_card("A stand-in introduction written by the test script.", ["Offer two choices and wait."])


def main():
    fam, key, state = sys.argv[1:4]
    proj = Project(state, key)
    proj.import_family(fam)
    run(proj)
    print(json.dumps(evaluate(proj, json.load(open(key, encoding="utf-8"))), indent=2))


if __name__ == "__main__":
    main()
