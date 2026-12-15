"""Score a run against the synthetic answer key, and compare with a code-only baseline.

The baseline is what code alone would say: the nearest-sounding candidate, and "I don't know" when even that
is far away. The gap between the baseline and the model is what the local model's judgment adds.
"""
from __future__ import annotations

import json

BASELINE_ABSTAIN_DISTANCE = 0.45


def evaluate(proj, key):
    truth = key["moments"]
    rows = proj.q("SELECT s.*, m.day, m.activity FROM suggestions s JOIN moments m ON m.id=s.moment_id ORDER BY m.day, m.time")
    tot = {"n": 0, "top1": 0, "top3": 0, "base_top1": 0, "knowable": 0, "babble": 0, "abstain_right": 0,
           "abstain_wrong": 0, "base_abstain_right": 0, "conf_sum": 0.0, "answered": 0, "answered_right": 0}
    by_day, by_kind = {}, {}
    for r in rows:
        t = truth.get(r["moment_id"])
        if t is None:
            continue
        ranked, abstain = json.loads(r["ranked"]), bool(r["abstain"])
        cands = json.loads(r["code_candidates"])
        meanings = [x["meaning"] for x in ranked]
        base_abstain = not cands or cands[0]["distance"] > BASELINE_ABSTAIN_DISTANCE
        base = None if base_abstain else cands[0]["meaning"]
        tm = t["meaning"]
        kind = t["kind"].split("+")[0] + (" with hint" if "+hint" in t["kind"] else "")
        tot["n"] += 1
        d = by_day.setdefault(r["day"], {"n": 0, "right": 0, "base_right": 0})
        k = by_kind.setdefault(kind, {"n": 0, "right": 0, "base_right": 0})
        d["n"] += 1
        k["n"] += 1
        if tm is None:
            tot["babble"] += 1
            ok = abstain or not meanings
            bok = base_abstain
            tot["abstain_right"] += ok
            tot["base_abstain_right"] += bok
        else:
            tot["knowable"] += 1
            ok = (not abstain) and bool(meanings) and meanings[0] == tm
            bok = base == tm
            tot["top1"] += ok
            tot["top3"] += (not abstain) and tm in meanings[:3]
            tot["base_top1"] += bok
            tot["abstain_wrong"] += abstain
        d["right"] += ok
        d["base_right"] += bok
        k["right"] += ok
        k["base_right"] += bok
        if ranked and not abstain:
            tot["answered"] += 1
            tot["conf_sum"] += ranked[0]["confidence"]
            tot["answered_right"] += tm is not None and meanings[0] == tm

    def pct(a, b):
        return round(a / b, 3) if b else None

    notes = proj.q1("SELECT patterns FROM notes ORDER BY id DESC LIMIT 1")
    declared = {p.get("pattern") for p in json.loads(notes["patterns"])} - {"OTHER"} if notes else set()
    real = {p for p, v in key.get("profile", {}).items() if v >= 0.5}
    out = {
        "moments_scored": tot["n"],
        "right_meaning_first": pct(tot["top1"], tot["knowable"]),
        "right_meaning_in_top3": pct(tot["top3"], tot["knowable"]),
        "code_only_baseline_first": pct(tot["base_top1"], tot["knowable"]),
        "correct_i_dont_know_on_babble": pct(tot["abstain_right"], tot["babble"]),
        "baseline_i_dont_know_on_babble": pct(tot["base_abstain_right"], tot["babble"]),
        "said_i_dont_know_on_real_words": pct(tot["abstain_wrong"], tot["knowable"]),
        "average_confidence_when_answering": pct(tot["conf_sum"], tot["answered"]),
        "accuracy_when_answering": pct(tot["answered_right"], tot["answered"]),
        "by_day": {str(dd): {"accuracy": pct(v["right"], v["n"]), "baseline": pct(v["base_right"], v["n"]), "moments": v["n"]}
                   for dd, v in sorted(by_day.items())},
        "by_kind": {kk: {"accuracy": pct(v["right"], v["n"]), "baseline": pct(v["base_right"], v["n"]), "moments": v["n"]}
                    for kk, v in sorted(by_kind.items())},
        "pattern_notes": {"declared": sorted(declared), "real_frequent_patterns": sorted(real),
                          "correct": sorted(declared & real), "missed": sorted(real - declared), "wrong": sorted(declared - real),
                          "precision": pct(len(declared & real), len(declared)), "recall": pct(len(declared & real), len(real))},
    }
    return out
