"""Command line: python -m ihearu <command> ..."""
from __future__ import annotations

import argparse
import json
import sys

from .service import Project, respell


def _dump(o):
    print(json.dumps(o, indent=2, ensure_ascii=False))


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="ihearu", description="A private glossary of a child's own words.")
    p.add_argument("--state", default="ihearu_state", help="folder for the glossary and recordings' text (private; default ./ihearu_state)")
    p.add_argument("--simulated-parent", help="answer_key.json from tools/make_synthetic_child.py, for a measured run only")
    sub = p.add_subparsers(dest="cmd", required=True)
    im = sub.add_parser("import", help="read a family folder")
    im.add_argument("folder")
    im.add_argument("--moments", default="moments.jsonl", help="moments file in the folder (moments_audio.jsonl to transcribe clips)")
    sub.add_parser("status")
    sub.add_parser("review", help="see the latest suggestions and the questions the model wants answered")
    c = sub.add_parser("confirm", help="a person says what a moment meant")
    c.add_argument("moment")
    c.add_argument("meaning", nargs="?", help="what it meant; leave out with --unknown")
    c.add_argument("--unknown", action="store_true", help="nobody knows what it meant")
    c.add_argument("--by", default="parent", choices=["parent", "child", "caregiver"])
    sub.add_parser("card", help="rebuild the printable caregiver card")
    sub.add_parser("glossary")
    e = sub.add_parser("eval", help="score against a synthetic answer key")
    e.add_argument("key")
    r = sub.add_parser("add-recording", help="transcribe a recording of the child locally and queue it")
    r.add_argument("wav")
    r.add_argument("--activity", default="")
    r.add_argument("--adult-said", default="")
    sub.add_parser("download-models", help="one-time download of the speech model (the only network step)")
    sub.add_parser("forget", help="delete everything IHearU has stored about this child")
    sub.add_parser("mcp", help="run the MCP server over stdio")
    a = p.parse_args(argv)
    proj = Project(a.state, a.simulated_parent)

    if a.cmd == "mcp":
        from .mcp_server import serve
        return serve(proj)
    if a.cmd == "import":
        _dump(proj.import_family(a.folder, a.moments))
    elif a.cmd == "status":
        _dump(proj.status())
    elif a.cmd == "glossary":
        for g in proj.glossary():
            print(f"{g['sounds_like']:>14}  = {g['meaning']:<12} ({g['context']}; confirmed by {g['confirmed_by']})")
    elif a.cmd == "review":
        for r in proj.q("SELECT s.*, m.child_said, m.activity, m.time, m.day FROM suggestions s JOIN moments m ON m.id=s.moment_id "
                        "WHERE m.status='suggested' ORDER BY m.day, m.time"):
            ranked = json.loads(r["ranked"])
            guess = "I don't know" if r["abstain"] else ", ".join(f"{x['meaning']} ({x['confidence']:.0%})" for x in ranked)
            print(f"{r['moment_id']}  day {r['day']} {r['time']} {r['activity']:<9} \"{respell(r['child_said'])}\" -> {guess}")
        qrow = proj.q1("SELECT items FROM questions ORDER BY id DESC LIMIT 1")
        if qrow:
            print("\nAsked to confirm first:")
            for i in json.loads(qrow["items"]):
                print(f"  {i['moment_id']}: {i.get('why', '')}")
        print("\nConfirm with: python -m ihearu confirm <moment> <meaning>   (or --unknown; add --by child if the child confirmed)")
    elif a.cmd == "confirm":
        proj.confirm(a.moment, None if a.unknown else a.meaning, by=a.by)
        print("Saved.")
    elif a.cmd == "card":
        print(proj.render_card())
    elif a.cmd == "eval":
        from .evalsuite import evaluate
        _dump(evaluate(proj, json.load(open(a.key, encoding="utf-8"))))
    elif a.cmd == "add-recording":
        _dump(proj.add_recording(a.wav, a.activity, a.adult_said))
    elif a.cmd == "download-models":
        from .audio import download
        print("Downloaded to", download())
    elif a.cmd == "forget":
        if input(f"Delete everything IHearU stored in {proj.dir}? Type FORGET: ").strip() == "FORGET":
            _dump(proj.forget_everything())
        else:
            print("Nothing deleted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
