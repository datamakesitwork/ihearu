"""IHearU core: the family's word list, the child's glossary, recorded moments, suggestions and confirmations.

The split of work:
  * Code turns each moment into candidates: glossary entries that sound alike, and words from the family's
    list as this child would probably say them (using the sound patterns the glossary shows), with distances.
  * The local model (PPLX 27B) decides: it weighs those candidates against the situation (activity, time, what
    the adult just said, what the child said earlier) and the child's patterns, gives up to three meanings with
    a confidence and a reason each, or says "I don't know". It also picks which moments to ask the family about
    next, writes the pattern notes and writes the caregiver card.
  * Only a person confirms a meaning (the parent, or the child where they can). The model has no confirm tool.
    For measuring, a "simulated parent" can answer from a synthetic answer key; those confirmations are labelled.
"""
from __future__ import annotations

import html
import json
import re
import sqlite3
import time
from pathlib import Path

from . import phonology as P

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS words(word TEXT PRIMARY KEY, ipa TEXT, category TEXT, contexts TEXT);
CREATE TABLE IF NOT EXISTS glossary(id INTEGER PRIMARY KEY, child_form TEXT, meaning TEXT, category TEXT, context TEXT,
  confirmed_by TEXT, how TEXT, moment_id TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS moments(id TEXT PRIMARY KEY, day INT, time TEXT, activity TEXT, adult_said TEXT, child_said TEXT,
  status TEXT DEFAULT 'new', confirmed_meaning TEXT, confirmed_by TEXT, ts REAL, audio TEXT, heard_raw TEXT);
CREATE TABLE IF NOT EXISTS suggestions(id INTEGER PRIMARY KEY, moment_id TEXT, ranked TEXT, abstain INT, reason TEXT,
  code_candidates TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, ts REAL, summary TEXT, patterns TEXT);
CREATE TABLE IF NOT EXISTS card(id INTEGER PRIMARY KEY, ts REAL, intro TEXT, tips TEXT);
CREATE TABLE IF NOT EXISTS questions(id INTEGER PRIMARY KEY, ts REAL, items TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, kind TEXT, detail TEXT);
"""
RESPELL = {"ɑ": "ah", "æ": "a", "ə": "uh", "ʌ": "u", "i": "ee", "ɪ": "i", "e": "ay", "ɛ": "e", "u": "oo", "ʊ": "oo",
           "o": "oh", "ɔ": "aw", "aɪ": "eye", "aʊ": "ow", "ɔɪ": "oy", "ɚ": "er", "ɝ": "er", "θ": "th", "ð": "th",
           "ʃ": "sh", "ʒ": "zh", "tʃ": "ch", "dʒ": "j", "ŋ": "ng", "j": "y", "g": "g"}
ARTICLES = {"the", "a", "an", "my", "some", "his", "her", "their", "your"}


def respell(form) -> str:
    """Rough everyday spelling of a phonetic form, for parents and caregivers: 'b ɑ b ɑ' -> 'bahbah'."""
    return "".join(RESPELL.get(p, p) for p in P.flat(form))


def now():
    return time.time()


class Project:
    def __init__(self, state_dir, simulated_parent_key=None):
        self.dir = Path(state_dir).resolve()
        self.dir.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.dir / "ihearu.db"), timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.key = None
        if simulated_parent_key:
            self.key = json.loads(Path(simulated_parent_key).read_text(encoding="utf-8"))
        self._learned_cache = None
        self._recogniser = None

    def recogniser(self):
        if self._recogniser is None:
            from .audio import Recogniser
            self._recogniser = Recogniser()
        return self._recogniser

    # ----- helpers --------------------------------------------------------------------
    def q(self, sql, *a):
        return self.db.execute(sql, a).fetchall()

    def q1(self, sql, *a):
        return self.db.execute(sql, a).fetchone()

    def x(self, sql, *a):
        return self.db.execute(sql, a)

    def meta(self, k, default=None):
        r = self.q1("SELECT v FROM meta WHERE k=?", k)
        return r["v"] if r else default

    def set_meta(self, k, v):
        self.x("INSERT INTO meta VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, str(v))

    def log(self, kind, detail=""):
        self.x("INSERT INTO events(ts,kind,detail) VALUES(?,?,?)", now(), kind, detail)
        self.db.commit()

    def child(self):
        return self.meta("child", "the child")

    # ----- import ---------------------------------------------------------------------
    def import_family(self, folder, moments_file="moments.jsonl"):
        """Read a family folder: words.json, glossary_seed.json (optional), moments (optional; a moment with an
        "audio" clip and no transcription is transcribed locally)."""
        root = Path(folder).resolve()
        if root == self.dir or self.dir in root.parents:
            raise ValueError("Keep the family folder and the state folder separate.")
        words = json.loads((root / "words.json").read_text(encoding="utf-8"))
        for w in words:
            P.parse(w["ipa"])
            self.x("INSERT OR REPLACE INTO words VALUES(?,?,?,?)", w["word"].lower(), w["ipa"], w.get("category", ""),
                   json.dumps(w.get("contexts", [])))
        n_g = n_m = 0
        g = root / "glossary_seed.json"
        if g.exists() and not self.q1("SELECT 1 FROM glossary LIMIT 1"):
            for e in json.loads(g.read_text(encoding="utf-8")):
                self.x("INSERT INTO glossary(child_form,meaning,category,context,confirmed_by,how,moment_id,ts) VALUES(?,?,?,?,?,?,?,?)",
                       e["child_form"], e["meaning"].lower(), e.get("category", ""), e.get("context", ""),
                       e.get("confirmed_by", "parent"), e.get("how", "entered by the family"), None, now())
                n_g += 1
        m = root / moments_file
        if m.exists():
            for line in m.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                mo = json.loads(line)
                if self.q1("SELECT 1 FROM moments WHERE id=?", mo["id"]):
                    continue
                said, raw, audio = mo.get("child_said"), None, mo.get("audio")
                if not said and audio:
                    said, raw = self.recogniser().transcribe(root / audio)
                if not said:
                    said = ""
                self.x("INSERT INTO moments(id,day,time,activity,adult_said,child_said,ts,audio,heard_raw) VALUES(?,?,?,?,?,?,?,?,?)",
                       mo["id"], mo.get("day", 1), mo.get("time", ""), mo.get("activity", ""), mo.get("adult_said", ""),
                       said, now(), audio, raw)
                n_m += 1
        if (root / "README.txt").exists() and "Kit" in (root / "README.txt").read_text(encoding="utf-8"):
            self.set_meta("child", "Kit")
        self.set_meta("family", str(root))
        self.db.commit()
        self._learned_cache = None
        self.log("import", f"{root} words={len(words)} glossary={n_g} moments={n_m}")
        return {"words": len(words), "glossary_entries_added": n_g, "moments_added": n_m, **self.status()}

    # ----- sound patterns -------------------------------------------------------------
    def word_ipa(self, word):
        r = self.q1("SELECT ipa FROM words WHERE word=?", word.lower())
        return r["ipa"] if r else None

    def pattern_evidence(self):
        """For each sound pattern, how many glossary words it could apply to and how many it helps explain."""
        ev = {p: {"applies_to": 0, "explains": 0, "examples": []} for p in P.ORDER}
        for g in self.q("SELECT child_form, meaning FROM glossary"):
            ipa = self.word_ipa(g["meaning"])
            if not ipa:
                continue
            child = P.flat(g["child_form"])
            for p in P.ORDER:
                if P.applicable(p, ipa):
                    ev[p]["applies_to"] += 1
                    if P.explains(p, ipa, child):
                        ev[p]["explains"] += 1
                        if len(ev[p]["examples"]) < 4:
                            ev[p]["examples"].append(f"{g['meaning']} ({P.pretty(ipa)}) -> {P.pretty(g['child_form'])}")
        for p, e in ev.items():
            e["share"] = round(e["explains"] / e["applies_to"], 2) if e["applies_to"] else None
            e["what_it_is"] = P.PROCESSES[p]
        return ev

    def learned(self):
        if self._learned_cache is None:
            ev = self.pattern_evidence()
            self._learned_cache = {p for p, e in ev.items() if e["applies_to"] >= 2 and (e["share"] or 0) >= 0.5}
        return self._learned_cache

    def predicted_form(self, word):
        ipa = self.word_ipa(word)
        if not ipa:
            return None
        return P.render(P.apply_processes(self.learned(), P.parse(ipa)))

    # ----- candidates -----------------------------------------------------------------
    def candidates(self, said, activity=None, k=8):
        best = {}

        def offer(meaning, dist, source, evidence):
            cur = best.get(meaning)
            if cur is None or dist < cur["distance"]:
                best[meaning] = {"meaning": meaning, "distance": dist, "source": source, "evidence": evidence}

        for g in self.q("SELECT child_form, meaning, context FROM glossary"):
            d = P.distance(P.flat(said), P.flat(g["child_form"]))
            offer(g["meaning"], d, "glossary", f"sounds like the confirmed '{respell(g['child_form'])}' [{P.pretty(g['child_form'])}] = {g['meaning']}")
        for w in self.q("SELECT word, ipa, contexts FROM words"):
            pred = self.predicted_form(w["word"])
            d1 = P.distance(P.flat(said), P.flat(pred))
            d2 = P.distance(P.flat(said), P.flat(w["ipa"]))
            if d1 <= d2:
                offer(w["word"], d1, "predicted", f"{w['word']} said with this child's usual patterns would sound like '{respell(pred)}' [{P.pretty(pred)}]")
            else:
                offer(w["word"], d2, "adult form", f"close to how adults say '{w['word']}' [{P.pretty(w['ipa'])}]")
        ctx = {w["word"]: json.loads(w["contexts"]) for w in self.q("SELECT word, contexts FROM words")}
        out = sorted(best.values(), key=lambda c: (c["distance"], c["meaning"]))[:k]
        for c in out:
            cx = ctx.get(c["meaning"])
            c["usual_at_this_activity"] = None if cx is None or not activity else (activity in cx or "any" in cx)
        return out

    # ----- the decoder loop -----------------------------------------------------------
    def _open_day(self):
        r = self.q1("SELECT min(day) d FROM moments WHERE status='new'")
        return r["d"] if r else None

    def pending(self, n=4):
        rows = self.q("SELECT * FROM moments WHERE status='new' ORDER BY day, time, id")
        if self.key is not None:
            d = self._open_day()
            rows = [r for r in rows if r["day"] == d]
        out = []
        for r in rows[:max(1, min(int(n), 8))]:
            earlier = self.q("SELECT time, confirmed_meaning FROM moments WHERE day=? AND time<=? AND id<>? AND status='confirmed' "
                             "ORDER BY time DESC LIMIT 3", r["day"], r["time"], r["id"])
            out.append({"moment_id": r["id"], "day": r["day"], "time": r["time"], "activity": r["activity"],
                        "adult_said_just_before": r["adult_said"],
                        "child_said": {"phonetic": P.pretty(r["child_said"]), "sounds_like": respell(r["child_said"])},
                        "earlier_today": [f"{e['time']} {e['confirmed_meaning']}" for e in earlier],
                        "candidates": self.candidates(r["child_said"], r["activity"])})
        left = self.q1("SELECT count(*) c FROM moments WHERE status='new'")["c"]
        return {"child": self.child(), "moments": out, "waiting_after_these": max(0, left - len(out)),
                "how": "For each moment, call ih_suggest with up to 3 meanings (most likely first), each with a confidence "
                       "from 0 to 1 and a short reason, or abstain=true if you can't tell. The candidates are hints, not limits."}

    def normalise(self, meaning):
        m = re.sub(r"[^\w\s']", " ", str(meaning).lower()).split()
        m = [t for t in m if t not in ARTICLES]
        text = " ".join(m)
        words = {r["word"] for r in self.q("SELECT word FROM words")} | {r["meaning"] for r in self.q("SELECT DISTINCT meaning FROM glossary")}
        if text in words:
            return text, True
        hits = sorted((w for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text)), key=len, reverse=True)
        return (hits[0], True) if hits else (text, False)

    def suggest(self, moment_id, suggestions, abstain=False, reason=""):
        m = self.q1("SELECT * FROM moments WHERE id=?", moment_id)
        if not m:
            raise ValueError(f"Unknown moment: {moment_id}")
        if m["status"] != "new":
            raise ValueError(f"{moment_id} already has a suggestion ({m['status']}).")
        problems, ranked = [], []
        for s in (suggestions or [])[:3]:
            try:
                conf = float(s.get("confidence", -1))
            except (TypeError, ValueError):
                conf = -1
            if not str(s.get("meaning", "")).strip():
                problems.append("a suggestion has no meaning")
                continue
            if not 0 <= conf <= 1:
                problems.append(f"confidence for '{s.get('meaning')}' must be between 0 and 1")
                continue
            norm, known = self.normalise(s["meaning"])
            ranked.append({"meaning": norm, "said_as": str(s["meaning"])[:60], "confidence": round(conf, 3),
                           "reason": str(s.get("reason", ""))[:300], "in_word_list": known})
        if not abstain and not ranked:
            problems.append("give at least one meaning, or abstain=true")
        if any(ranked[i]["confidence"] < ranked[i + 1]["confidence"] for i in range(len(ranked) - 1)):
            problems.append("list the meanings from most to least likely (confidence must not go up)")
        if sum(r["confidence"] for r in ranked) > 1.0001:
            problems.append("the confidences add up to more than 1; they are probabilities of different meanings")
        if problems:
            return {"accepted": False, "problems": problems}
        cands = self.candidates(m["child_said"], m["activity"], k=5)
        self.x("INSERT INTO suggestions(moment_id,ranked,abstain,reason,code_candidates,ts) VALUES(?,?,?,?,?,?)",
               moment_id, json.dumps(ranked), int(bool(abstain)), str(reason)[:300], json.dumps(cands), now())
        self.x("UPDATE moments SET status='suggested' WHERE id=?", moment_id)
        self.db.commit()
        self.log("suggest", f"{moment_id} abstain={bool(abstain)} top={ranked[0]['meaning'] if ranked else '-'}")
        res = {"accepted": True, "moment_id": moment_id}
        if self.key is not None:
            res["simulated_parent"] = self._simulate_parent_if_day_done(m["day"])
        return res

    def confirm(self, moment_id, meaning, by="parent", how="confirmed in IHearU"):
        """A person says what the moment meant (meaning=None: nobody knows). Not exposed to the model."""
        if by not in ("parent", "child", "caregiver", "simulated parent (answer key)"):
            raise ValueError("by must be parent, child or caregiver")
        m = self.q1("SELECT * FROM moments WHERE id=?", moment_id)
        if not m:
            raise ValueError(f"Unknown moment: {moment_id}")
        if meaning is None or str(meaning).strip() == "":
            self.x("UPDATE moments SET status='unknown', confirmed_by=? WHERE id=?", by, moment_id)
        else:
            meaning = str(meaning).strip().lower()
            cat = self.q1("SELECT category FROM words WHERE word=?", meaning)
            self.x("UPDATE moments SET status='confirmed', confirmed_meaning=?, confirmed_by=? WHERE id=?", meaning, by, moment_id)
            self.x("INSERT INTO glossary(child_form,meaning,category,context,confirmed_by,how,moment_id,ts) VALUES(?,?,?,?,?,?,?,?)",
                   m["child_said"], meaning, cat["category"] if cat else "", f"{m['activity']}, day {m['day']} {m['time']}",
                   by, how, moment_id, now())
        self._learned_cache = None
        self.db.commit()
        self.log("confirm", f"{moment_id} {meaning} by {by}")

    def _simulate_parent_if_day_done(self, day):
        if self.q1("SELECT 1 FROM moments WHERE day=? AND status='new' LIMIT 1", day):
            return None
        done = 0
        for r in self.q("SELECT id FROM moments WHERE day=? AND status='suggested'", day):
            truth = self.key["moments"].get(r["id"], {}).get("meaning")
            self.confirm(r["id"], truth, by="simulated parent (answer key)", how="evaluation run")
            done += 1
        return f"Day {day} finished: the simulated parent confirmed {done} moments, so the glossary now has " \
               f"{self.q1('SELECT count(*) c FROM glossary')['c']} entries. Call ih_pending for the next day."

    def add_recording(self, wav, activity="", adult_said="", day=None, clock=""):
        """A person adds a new recording of the child: it is transcribed locally and queued for a suggestion."""
        said, raw = self.recogniser().transcribe(wav)
        n = self.q1("SELECT count(*) c FROM moments")["c"] + 1
        mid = f"R-{n:04d}"
        day = day or (self.q1("SELECT coalesce(max(day),0)+0 d FROM moments")["d"] or 1)
        self.x("INSERT INTO moments(id,day,time,activity,adult_said,child_said,ts,audio,heard_raw) VALUES(?,?,?,?,?,?,?,?,?)",
               mid, day, clock or time.strftime("%H:%M"), activity, adult_said, said, now(), str(wav), raw)
        self.db.commit()
        self.log("recording", mid)
        return {"moment_id": mid, "heard": P.pretty(said), "sounds_like": respell(said)}

    def skip(self, moment_id):
        self.x("UPDATE moments SET status='skipped' WHERE id=?", moment_id)
        self.db.commit()

    # ----- notes, questions, card -----------------------------------------------------
    def save_notes(self, summary, patterns):
        bad = [p.get("pattern") for p in patterns or [] if p.get("pattern") not in P.PROCESSES and p.get("pattern") != "OTHER"]
        if bad:
            return {"accepted": False, "problems": [f"unknown pattern names {bad}; use {sorted(P.PROCESSES)} or OTHER"]}
        if re.search(r"(?i)\b(delay(ed)?|disorder|severe|severity|behind|diagnos\w*|abnormal|age[- ]appropriate)\b", summary or ""):
            return {"accepted": False, "problems": ["describe what the child does; do not judge, compare with age norms or diagnose"]}
        self.x("INSERT INTO notes(ts,summary,patterns) VALUES(?,?,?)", now(), str(summary)[:2000], json.dumps(patterns or []))
        self.db.commit()
        self.log("notes", f"{len(patterns or [])} patterns")
        return {"accepted": True}

    def queue_questions(self, items):
        ids = {r["id"] for r in self.q("SELECT id FROM moments WHERE status IN ('suggested','new')")}
        items = [i for i in (items or []) if i.get("moment_id") in ids][:10]
        self.x("INSERT INTO questions(ts,items) VALUES(?,?)", now(), json.dumps(items))
        self.db.commit()
        return {"accepted": True, "queued": len(items)}

    def write_card(self, intro, tips):
        if re.search(r"(?i)\b(delay(ed)?|disorder|diagnos\w*|abnormal)\b", (intro or "") + " ".join(tips or [])):
            return {"accepted": False, "problems": ["the card is for caregivers: describe how to understand the child, no clinical labels"]}
        self.x("INSERT INTO card(ts,intro,tips) VALUES(?,?,?)", now(), str(intro)[:1500], json.dumps([str(t)[:300] for t in (tips or [])][:8]))
        self.db.commit()
        path = self.render_card()
        return {"accepted": True, "card": str(path)}

    def render_card(self):
        c = self.q1("SELECT * FROM card ORDER BY id DESC LIMIT 1")
        n = self.q1("SELECT * FROM notes ORDER BY id DESC LIMIT 1")
        rows = {}
        for g in self.q("SELECT child_form, meaning, category, context FROM glossary ORDER BY category, meaning"):
            rows.setdefault(g["meaning"], {"sounds": set(), "category": g["category"] or "other"})
            rows[g["meaning"]]["sounds"].add(respell(g["child_form"]))
        by_cat = {}
        for meaning, r in rows.items():
            by_cat.setdefault(r["category"], []).append((meaning, sorted(r["sounds"])[:3]))
        e = html.escape
        name = e(self.child())
        parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>How to understand {name}</title><style>"
                 "body{font-family:Segoe UI,Arial,sans-serif;font-size:10pt;margin:24px;color:#222}h1{margin:0 0 4px}"
                 "h2{font-size:11pt;color:#0b4f8a;border-bottom:1px solid #ccd;margin:14px 0 4px}"
                 ".cols{columns:3;column-gap:24px}.w{break-inside:avoid;margin:0 0 3px}.s{color:#555}"
                 "@page{size:Letter;margin:0.5in}</style></head><body>",
                 f"<h1>How to understand {name}</h1>",
                 f"<p>{e(c['intro']) if c else ''}</p>"]
        if c and json.loads(c["tips"]):
            parts.append("<h2>Tips</h2><ul>" + "".join(f"<li>{e(t)}</li>" for t in json.loads(c["tips"])) + "</ul>")
        if n:
            parts.append(f"<h2>How {name} says words</h2><p>{e(n['summary'])}</p>")
        parts.append(f"<h2>{name}'s words</h2><div class='cols'>")
        for cat in sorted(by_cat):
            parts.append(f"<div class='w'><b>{e(cat)}</b></div>")
            for meaning, sounds in sorted(by_cat[cat]):
                parts.append(f"<div class='w'>\"{e(' / '.join(sounds))}\" <span class='s'>means</span> <b>{e(meaning)}</b></div>")
        parts.append("</div><p class='s'>Made with IHearU on the family's own computer. Every meaning here was confirmed by "
                     "the family. If you aren't sure, offer two choices and let them point or answer.</p></body></html>")
        out = self.dir / "caregiver_card.html"
        out.write_text("".join(parts), encoding="utf-8")
        return out

    # ----- status ---------------------------------------------------------------------
    def status(self):
        c = {r["status"]: r["n"] for r in self.q("SELECT status, count(*) n FROM moments GROUP BY status")}
        g = self.q1("SELECT count(*) n FROM glossary")["n"]
        st = {"child": self.child(), "words_in_list": self.q1("SELECT count(*) n FROM words")["n"], "glossary_entries": g,
              "moments": c, "patterns_seen_in_glossary": sorted(self.learned()), "simulated_parent": self.key is not None}
        if not self.meta("family"):
            st["next"] = "Call ih_import with the family folder."
        elif c.get("new"):
            st["next"] = "Call ih_pending and suggest meanings for each moment."
        elif not self.q1("SELECT 1 FROM notes LIMIT 1"):
            st["next"] = "Call ih_patterns and write the pattern notes with ih_save_notes."
        elif not self.q1("SELECT 1 FROM card LIMIT 1"):
            st["next"] = "Write the caregiver card with ih_write_card."
        else:
            st["next"] = "Done for now. Tell the family what to confirm (ih_queue_questions) and where the card is."
        return st

    def glossary(self):
        return [{"meaning": g["meaning"], "sounds_like": respell(g["child_form"]), "phonetic": P.pretty(g["child_form"]),
                 "context": g["context"], "confirmed_by": g["confirmed_by"]} for g in self.q("SELECT * FROM glossary ORDER BY meaning")]

    def forget_everything(self):
        self.db.close()
        for f in list(self.dir.glob("*")):
            if f.is_file():
                f.unlink()
        return {"deleted": str(self.dir)}
