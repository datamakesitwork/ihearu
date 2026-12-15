"""MCP server (stdio) so Perplexity Portable Computer can drive IHearU.

Register it under Settings > MCP servers > Add server > Local (stdio):
    command: <absolute path to python.exe>
    args:    -m ihearu --state <absolute state folder> mcp
             (for a measured run on the synthetic child, add: --simulated-parent <absolute path to answer_key.json>)
    working directory / PYTHONPATH: the repo folder that contains the `ihearu` package

The model suggests meanings, writes notes and the caregiver card, and picks what to ask the family. It cannot
confirm a meaning: only a person can (python -m ihearu confirm ...), or the labelled simulated parent in a
measured run.
"""
from __future__ import annotations

import json
import sys
import traceback

PROTOCOL = "2025-06-18"
MAX_CHARS = 24000


def _compact(obj):
    s = json.dumps(obj, separators=(",", ":"), ensure_ascii=False)
    return s if len(s) <= MAX_CHARS else s[:MAX_CHARS] + f'..."TRUNCATED {len(s) - MAX_CHARS} characters"'


def make_tools(proj):
    obj = {"type": "object"}
    return {
        "ih_status": (lambda a: proj.status(), "Where things stand and what to do next.", {**obj, "properties": {}}),
        "ih_import": (lambda a: proj.import_family(a["folder"], a.get("moments_file", "moments.jsonl")),
                      "Read a family folder (words.json, glossary_seed.json, moments.jsonl). Read-only.",
                      {**obj, "properties": {"folder": {"type": "string"}, "moments_file": {"type": "string"}}, "required": ["folder"]}),
        "ih_pending": (lambda a: proj.pending(int(a.get("n", 4))),
                       "The next recorded moments that need a suggested meaning: what was happening, what the adult said just "
                       "before, how the child's sounds were heard, and code's candidates (glossary look-alikes and words as this "
                       "child would probably say them, with sound distances; lower is closer).",
                       {**obj, "properties": {"n": {"type": "integer"}}}),
        "ih_suggest": (lambda a: proj.suggest(a["moment_id"], a.get("suggestions") or [], bool(a.get("abstain")), a.get("reason", "")),
                       "Suggest what one moment meant: up to 3 meanings, most likely first, each with confidence 0-1 (they are "
                       "probabilities, so they add up to at most 1) and a short reason; or abstain=true with a reason when it "
                       "can't be told (babble, too unclear). Never invent certainty.",
                       {**obj, "properties": {
                           "moment_id": {"type": "string"}, "abstain": {"type": "boolean"}, "reason": {"type": "string"},
                           "suggestions": {"type": "array", "items": {**obj, "properties": {
                               "meaning": {"type": "string"}, "confidence": {"type": "number"}, "reason": {"type": "string"}},
                               "required": ["meaning", "confidence"]}}},
                        "required": ["moment_id"]}),
        "ih_glossary": (lambda a: proj.glossary(), "Every confirmed word: how the child says it and what it means.", {**obj, "properties": {}}),
        "ih_patterns": (lambda a: proj.pattern_evidence(),
                        "Evidence from the glossary for each common sound pattern: how many words it could apply to, how many "
                        "it helps explain, and examples.", {**obj, "properties": {}}),
        "ih_save_notes": (lambda a: proj.save_notes(a.get("summary", ""), a.get("patterns") or []),
                          "Save plain-words notes on how this child says words, for the family and caregivers. List the "
                          "patterns you are confident about (pattern = one of the names from ih_patterns, or OTHER), each "
                          "with examples. Describe; never judge, compare with age norms or diagnose.",
                          {**obj, "properties": {"summary": {"type": "string"}, "patterns": {"type": "array", "items": {
                              **obj, "properties": {"pattern": {"type": "string"}, "in_plain_words": {"type": "string"},
                                                    "examples": {"type": "array", "items": {"type": "string"}}},
                              "required": ["pattern"]}}}, "required": ["summary", "patterns"]}),
        "ih_queue_questions": (lambda a: proj.queue_questions(a.get("items") or []),
                               "Pick the moments most worth asking the family about next (up to 10), with why.",
                               {**obj, "properties": {"items": {"type": "array", "items": {
                                   **obj, "properties": {"moment_id": {"type": "string"}, "why": {"type": "string"}}}}}}),
        "ih_write_card": (lambda a: proj.write_card(a.get("intro", ""), a.get("tips") or []),
                          "Write the caregiver card's introduction and up to 8 tips for a babysitter, teacher or nurse. Code adds "
                          "the confirmed words and the pattern notes and saves a printable page.",
                          {**obj, "properties": {"intro": {"type": "string"}, "tips": {"type": "array", "items": {"type": "string"}}},
                           "required": ["intro"]}),
    }


def serve(proj):
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    tools = make_tools(proj)

    def send(msg):
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        try:
            if method == "initialize":
                result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                          "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": "ihearu", "version": "0.1.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (_, d, s) in tools.items()]}
            elif method == "tools/call":
                name, args = params.get("name"), params.get("arguments") or {}
                if name not in tools:
                    raise LookupError(f"Unknown tool: {name}")
                try:
                    out, err = tools[name][0](args), False
                except Exception as e:  # noqa: BLE001
                    out, err = {"error": f"{type(e).__name__}: {e}"}, True
                    print(traceback.format_exc(), file=sys.stderr)
                result = {"content": [{"type": "text", "text": _compact(out)}], "isError": err}
            elif rid is None:
                continue
            else:
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}})
                continue
            if rid is not None:
                send({"jsonrpc": "2.0", "id": rid, "result": result})
        except Exception as e:  # noqa: BLE001
            if rid is not None:
                send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": str(e)}})
    return 0
