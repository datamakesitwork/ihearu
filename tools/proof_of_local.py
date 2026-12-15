"""Proof-of-local pack for a Portable Computer run.

Run it in a PowerShell window just before you start the task, and press Enter when the task is done:

    python tools/proof_of_local.py --state C:\\bb_demo\\state

It writes proof/<date-time>/ with:
  summary.md     the evidence in plain words, plus a checklist for the screenshots only a person can take
  gpu.csv        GPU utilisation, memory and power every few seconds (the RTX PRO 6000 doing the work)
  network.csv    every TCP connection the watched processes held to an address outside this machine
  before.json / after.json   full snapshots, including the local model server's counters if one is found
  SHA256SUMS     hashes of the files above

What it can and cannot show:
  * The model server's counters (calls, tokens) prove inference ran on this machine, if Portable Computer
    exposes them on a loopback port (it does on Linux GB10 machines; Windows is unknown until test 16).
  * The network witness samples connections every few seconds. Short connections between samples can be
    missed, and an open connection does not show what was sent. The strongest proof is still a run with the
    network unplugged after sign-in, plus Perplexity's own credits display before and after.
  * It only reads local information and only talks to 127.0.0.1. It sends nothing anywhere.

Standard library only. The network witness and process names need Windows (netstat/tasklist).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import ipaddress
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

WINDOWS = os.name == "nt"
DEFAULT_WATCH = r"perplexity|vllm|python|wslrelay|vmmem|docker"
DISCOVER = r"perplexity|vllm|wslrelay|docker"     # processes whose loopback ports may serve model counters
METRICS = ["vllm:request_success_total", "vllm:prompt_tokens_total", "vllm:generation_tokens_total",
           "vllm:prefix_cache_hits_total", "vllm:prefix_cache_queries_total", "vllm:num_preemptions_total",
           "vllm:time_to_first_token_seconds_sum", "vllm:time_to_first_token_seconds_count",
           "vllm:e2e_request_latency_seconds_sum", "vllm:e2e_request_latency_seconds_count"]


def sh(cmd, timeout=15):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=0x08000000 if WINDOWS else 0)  # no console window
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def processes():
    out = sh(["tasklist", "/fo", "csv", "/nh"]) if WINDOWS else sh(["ps", "-eo", "pid=,comm="])
    procs = {}
    if not out:
        return procs
    if WINDOWS:
        for row in csv.reader(out.splitlines()):
            if len(row) >= 2 and row[1].isdigit():
                procs[int(row[1])] = row[0]
    else:
        for line in out.splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) == 2 and parts[0].isdigit():
                procs[int(parts[0])] = parts[1]
    return procs


def _split_addr(a):
    if a.startswith("["):
        host, _, port = a[1:].partition("]:")
    else:
        host, _, port = a.rpartition(":")
    return host.split("%")[0], port


def scope(host):
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "unknown"
    if ip.is_loopback or ip.is_unspecified:
        return "this machine"
    if not ip.is_global:      # private, link-local, and VPN/CGNAT ranges such as Tailscale's 100.64.0.0/10
        return "local network"
    return "internet"


def connections():
    """TCP connections as dicts, or None if netstat is unavailable."""
    if not WINDOWS:
        return None
    out = sh(["netstat", "-ano"])
    if not out:
        return None
    rows = []
    for line in out.splitlines():
        f = line.split()
        if len(f) == 5 and f[0] == "TCP" and f[4].isdigit():
            lh, lp = _split_addr(f[1])
            rh, rp = _split_addr(f[2])
            rows.append({"local": lh, "lport": lp, "remote": rh, "rport": rp, "state": f[3], "pid": int(f[4])})
    return rows


def gpu():
    out = sh(["nvidia-smi", "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,power.draw",
              "--format=csv,noheader,nounits"])
    if not out:
        return None
    rows = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) == 6:
            def num(x):
                try:
                    return float(x)
                except ValueError:
                    return None
            rows.append({"gpu": p[0], "name": p[1], "util_pct": num(p[2]), "mem_used_mib": num(p[3]),
                         "mem_total_mib": num(p[4]), "power_w": num(p[5])})
    return rows


def gpu_apps():
    out = sh(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader,nounits"])
    apps = []
    for line in (out or "").strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) == 3 and p[2].replace(".", "").isdigit():
            apps.append({"pid": p[0], "process": p[1], "mem_mib": float(p[2])})
    return apps


def fetch_metrics(url):
    host = urllib.parse.urlparse(url).hostname or ""
    if scope(host) != "this machine" and host != "localhost":
        raise ValueError("Refusing: the metrics URL must be on this machine (127.0.0.1 or localhost).")
    with urllib.request.urlopen(url, timeout=2) as r:
        text = r.read(4_000_000).decode("utf-8", "replace")
    if "vllm:" not in text:
        return None
    sums, info = {}, {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([a-zA-Z_:][\w:]*)(\{[^}]*\})?\s+([-+0-9.eEinfNa]+)", line)
        if not m:
            continue
        name, labels, val = m.group(1), m.group(2) or "", m.group(3)
        if name == "vllm:cache_config_info":
            info = dict(re.findall(r'(\w+)="([^"]*)"', labels))
            continue
        try:
            sums[name] = sums.get(name, 0.0) + float(val)
        except ValueError:
            pass
    model = re.search(r'model_name="([^"]+)"', text)
    return {"url": url, "model": model.group(1) if model else None, "counters": sums, "cache_config": info}


def discover_metrics(conns, procs, watch):
    """Try /metrics on loopback ports that watched processes listen on."""
    if not conns:
        return None, []
    tried = []
    rx = re.compile(watch, re.I)
    ports = sorted({c["lport"] for c in conns if c["state"] == "LISTENING" and rx.search(procs.get(c["pid"], ""))
                    and scope(c["local"]) == "this machine"}, key=lambda p: int(p) if p.isdigit() else 0)
    for port in ports[:40]:
        url = f"http://127.0.0.1:{port}/metrics"
        tried.append(url)
        try:
            m = fetch_metrics(url)
            if m:
                return m, tried
        except Exception:  # noqa: BLE001
            continue
    return None, tried


def snapshot(args, metrics_url):
    procs = processes()
    conns = connections()
    snap = {"time": dt.datetime.now().isoformat(timespec="seconds"), "gpu": gpu(), "gpu_apps": gpu_apps(),
            "watched_processes": sorted({n for n in procs.values() if re.search(args.watch, n, re.I)})}
    m = None
    if metrics_url:
        try:
            m = fetch_metrics(metrics_url)
        except Exception as e:  # noqa: BLE001
            snap["metrics_error"] = f"{type(e).__name__}: {e}"
    else:
        m, tried = discover_metrics(conns, procs, DISCOVER)
        snap["metrics_ports_tried"] = tried
    snap["metrics"] = m
    return snap, conns, procs


def tool_activity(state, t0, t1):
    """What the tool recorded during the window: Black Bar (blackbar.db) or Asset Librarian (catalog.db)."""
    root = Path(state)
    db = root / "blackbar.db"
    if db.exists():
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        ev = con.execute("SELECT kind, detail FROM events WHERE ts BETWEEN ? AND ?", (t0, t1)).fetchall()
        items = con.execute("SELECT pass, status, count(*) c FROM items WHERE ts BETWEEN ? AND ? GROUP BY pass, status",
                            (t0, t1)).fetchall()
        con.close()
        return {"tool": "Black Bar", "lines": [
            f"Chunks submitted: {sum(1 for e in ev if e['kind'] == 'submit' and e['detail'].startswith('mark'))} in the mark pass, "
            f"{sum(1 for e in ev if e['kind'] == 'submit' and e['detail'].startswith('audit'))} in the audit pass; "
            f"renders: {sum(1 for e in ev if e['kind'] == 'render')}",
            "Items: " + (", ".join(f"{r['pass']} {r['status']} {r['c']}" for r in items) or "none")]}
    if (root / "ihearu.db").exists():
        con = sqlite3.connect(f"file:{(root / 'ihearu.db').as_posix()}?mode=ro", uri=True)
        ev = con.execute("SELECT kind, count(*) FROM events WHERE ts BETWEEN ? AND ? GROUP BY kind", (t0, t1)).fetchall()
        con.close()
        c = dict(ev)
        return {"tool": "IHearU", "lines": [
            f"Meanings suggested by the model: {c.get('suggest', 0)}; confirmed by a person or the simulated parent: {c.get('confirm', 0)}",
            f"Pattern notes written: {c.get('notes', 0)}"]}
    if (root / "catalog.db").exists():
        def changed(folder, pred):
            d = root / folder
            return sorted(p.name for p in d.glob("*") if p.is_file() and pred(p.name) and t0 <= p.stat().st_mtime <= t1) if d.is_dir() else []
        plans = changed("plans", lambda n: n.endswith(".json") and not n.endswith(".approved.json"))
        approvals = changed("plans", lambda n: n.endswith(".approved.json"))
        journals = changed("journal", lambda n: True)
        scanned = t0 <= (root / "catalog.db").stat().st_mtime <= t1
        return {"tool": "Asset Librarian", "lines": [
            f"Catalog updated during the window: {'yes' if scanned else 'no'}",
            f"Plans written or revised by the model: {len(plans)} ({', '.join(plans) or 'none'})",
            f"Approvals by a person: {len(approvals)}; runs applied (journals): {len(journals)}"]}
    return None


def sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description="Collect evidence that a Portable Computer run stayed on this machine.")
    ap.add_argument("--out", default="proof", help="parent folder for the pack (default ./proof)")
    ap.add_argument("--state", help="the tool's state folder (Black Bar or Asset Librarian), to count what the model did during the run")
    ap.add_argument("--metrics-url", help="local model server metrics, e.g. http://127.0.0.1:18080/metrics (found by test 16)")
    ap.add_argument("--interval", type=float, default=3.0, help="seconds between samples (default 3)")
    ap.add_argument("--minutes", type=float, help="stop by itself after this long instead of waiting for Enter")
    ap.add_argument("--watch", default=DEFAULT_WATCH, help="regex of process names to watch (default: %(default)s)")
    ap.add_argument("--label", default="", help="a name for this run, e.g. 'black-bar test 20'")
    args = ap.parse_args(argv)

    out = Path(args.out) / dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    print(f"Proof pack: {out}")
    t0 = time.time()
    before, conns, procs = snapshot(args, args.metrics_url)
    metrics_url = args.metrics_url or (before["metrics"] or {}).get("url")
    (out / "before.json").write_text(json.dumps(before, indent=2), encoding="utf-8")
    print("Model server counters:", f"found at {metrics_url}" if metrics_url else "not found (see summary)")

    stop = threading.Event()
    gpu_rows, seen = [], {}
    watch_rx = re.compile(args.watch, re.I)
    own_pid = os.getpid()

    def sample():
        while not stop.is_set():
            ts = dt.datetime.now().isoformat(timespec="seconds")
            for g in gpu() or []:
                gpu_rows.append({"time": ts, **g})
            pr = processes()
            for c in connections() or []:
                name = pr.get(c["pid"], "?")
                if c["pid"] == own_pid or not watch_rx.search(name) or c["state"] == "LISTENING":
                    continue
                sc = scope(c["remote"])
                if sc == "this machine":
                    continue
                k = (name, c["remote"], c["rport"])
                if k not in seen:
                    seen[k] = {"process": name, "remote": c["remote"], "port": c["rport"], "scope": sc,
                               "first_seen": ts, "last_seen": ts, "samples": 0}
                seen[k]["last_seen"] = ts
                seen[k]["samples"] += 1
            stop.wait(args.interval)

    th = threading.Thread(target=sample, daemon=True)
    th.start()
    if args.minutes is not None:
        print(f"Sampling for {args.minutes} minutes...")
        stop.wait(args.minutes * 60)
    else:
        try:
            input("Sampling. Run the task in Portable Computer, then press Enter here when it has finished. ")
        except EOFError:
            print(f"No keyboard: create the file {out / 'STOP'} to finish.")
            while not (out / "STOP").exists():
                time.sleep(1)
    stop.set()
    th.join(timeout=args.interval + 20)
    t1 = time.time()

    after, _, _ = snapshot(args, metrics_url)
    (out / "after.json").write_text(json.dumps(after, indent=2), encoding="utf-8")
    with open(out / "gpu.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["time", "gpu", "name", "util_pct", "mem_used_mib", "mem_total_mib", "power_w"])
        w.writeheader()
        w.writerows(gpu_rows)
    net = sorted(seen.values(), key=lambda r: (r["scope"] != "internet", r["process"], r["remote"]))
    with open(out / "network.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["process", "remote", "port", "scope", "first_seen", "last_seen", "samples"])
        w.writeheader()
        w.writerows(net)

    bb = tool_activity(args.state, t0, t1) if args.state else None
    summary = make_summary(args, before, after, gpu_rows, net, bb, t0, t1, metrics_url)
    (out / "summary.md").write_text(summary, encoding="utf-8")
    sums = "".join(f"{sha256(out / n)}  {n}\n" for n in ("summary.md", "before.json", "after.json", "gpu.csv", "network.csv"))
    (out / "SHA256SUMS").write_text(sums, encoding="utf-8")
    print(summary)
    print(f"Saved {out}")
    return 0


def make_summary(args, before, after, gpu_rows, net, bb, t0, t1, metrics_url):
    mins = (t1 - t0) / 60
    L = [f"# Proof of local run{': ' + args.label if args.label else ''}", "",
         f"Window: {before['time']} to {after['time']} ({mins:.1f} minutes). Machine: {os.environ.get('COMPUTERNAME', '?')}. "
         f"Sampled every {args.interval:g} s.", ""]
    L += ["## Model server on this machine"]
    mb, ma = before.get("metrics"), after.get("metrics")
    if mb and ma:
        d = {k: ma["counters"].get(k, 0) - mb["counters"].get(k, 0) for k in METRICS}
        calls = d["vllm:request_success_total"]
        hits, queries = d["vllm:prefix_cache_hits_total"], d["vllm:prefix_cache_queries_total"]
        ttft_n, lat_n = d["vllm:time_to_first_token_seconds_count"], d["vllm:e2e_request_latency_seconds_count"]
        L += [f"- Source: {metrics_url} (model: {ma.get('model') or 'not reported'})",
              f"- Model calls during the run: {calls:.0f}",
              f"- Prompt tokens: {d['vllm:prompt_tokens_total']:.0f}" +
              (f" ({hits / queries:.0%} served from the prefix cache)" if queries else ""),
              f"- Generated tokens: {d['vllm:generation_tokens_total']:.0f}",
              f"- Average time to first token: {d['vllm:time_to_first_token_seconds_sum'] / ttft_n:.1f} s" if ttft_n else "- Time to first token: no data",
              f"- Average time per call: {d['vllm:e2e_request_latency_seconds_sum'] / lat_n:.1f} s" if lat_n else "- Time per call: no data",
              f"- Preemptions: {d['vllm:num_preemptions_total']:.0f}",
              "- Counters reset when the model server restarts; if any number is negative, it restarted during the run."]
    else:
        L += ["- Not found. Portable Computer did not expose model-server counters on a loopback port that this script could see "
              f"(tried: {', '.join(before.get('metrics_ports_tried') or []) or 'none'}). If test 16 found one, re-run with --metrics-url. "
              "The GPU samples below and Perplexity's credits display are the evidence instead."]
    L += ["", "## GPU"]
    if gpu_rows:
        util = [r["util_pct"] for r in gpu_rows if r["util_pct"] is not None]
        mem = [r["mem_used_mib"] for r in gpu_rows if r["mem_used_mib"] is not None]
        pw = [r["power_w"] for r in gpu_rows if r["power_w"] is not None]
        L += [f"- {gpu_rows[0]['name']}: {len(gpu_rows)} samples",
              f"- Utilisation: average {sum(util) / len(util):.0f}%, peak {max(util):.0f}%" if util else "- Utilisation: no data",
              f"- Memory used: {min(mem):.0f} to {max(mem):.0f} MiB of {gpu_rows[0]['mem_total_mib']:.0f}" if mem else "- Memory: no data",
              f"- Power: average {sum(pw) / len(pw):.0f} W, peak {max(pw):.0f} W, about {sum(pw) / len(pw) * mins / 60:.1f} Wh for the run" if pw else "- Power: no data"]
        apps = after.get("gpu_apps") or before.get("gpu_apps") or []
        if apps:
            L += ["- Processes holding GPU memory: " + ", ".join(f"{a['process'].split(chr(92))[-1]} {a['mem_mib']:.0f} MiB" for a in apps)]
    else:
        L += ["- nvidia-smi not available."]
    L += ["", "## Network witness"]
    if not WINDOWS:
        L += ["- Not collected: this version reads connections with Windows netstat only."]
    else:
        inet = [r for r in net if r["scope"] == "internet"]
        L += [f"- Watched processes (regex `{args.watch}`): {', '.join(before['watched_processes']) or 'none running'}"]
        if inet:
            L += [f"- Connections to internet addresses seen during the run: {len(inet)} (details in network.csv). "
                  "An open connection does not show what was sent; sign-in, updates and telemetry also use connections. "
                  "Compare with a run with the network unplugged."]
            for r in inet[:15]:
                L += [f"  - {r['process']} -> {r['remote']}:{r['port']} ({r['first_seen'][11:]} to {r['last_seen'][11:]}, {r['samples']} samples)"]
        else:
            L += ["- No connections from watched processes to internet addresses were seen. Sampling can miss connections shorter than "
                  f"{args.interval:g} s."]
        lan = [r for r in net if r["scope"] == "local network"]
        if lan:
            L += [f"- Connections to local-network addresses (NAS, printers, other PCs): {len(lan)}, in network.csv."]
    if bb:
        L += ["", f"## What happened in {bb['tool']} during the window"] + [f"- {x}" for x in bb["lines"]]
    L += ["", "## Checklist (a person fills this in, with screenshots saved next to this file)",
          "- [ ] Model menu shows PPLX 27B under Local", "- [ ] Settings > Local Inference: web search, web connectors and cloud models all set to Never allow",
          "- [ ] Credits before the run: ______  after: ______ (as reported by Perplexity for the session)",
          "- [ ] Network: connected / unplugged after sign-in", "- [ ] The task finished without asking to use the cloud", ""]
    return "\n".join(L)


if __name__ == "__main__":
    sys.exit(main())
