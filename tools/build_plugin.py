"""Check the Perplexity plugin folder and build a reproducible zip for upload.

    python tools/build_plugin.py            -> dist/<name>-plugin.zip

Checks the rules from Perplexity's Help Center: plugin.json at the root with a `name`, a description of at
most 1,024 characters, every skill a folder with SKILL.md whose front matter has a valid `name` (lowercase
letters, digits and single hyphens, 1 to 64 characters) and a `description` of at most 1,024 characters,
at most 32 skills, 1,000 files and 20 MB. The zip has fixed dates and sorted entries, so the same folder
always gives the same bytes.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "perplexity-plugin"
NAME_RX = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def front_matter(text):
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not m:
        return None
    fm = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        if sep and not line.startswith((" ", "\t")):
            fm[k.strip()] = v.strip().strip('"').strip("'")
    return fm


def check(src=SRC):
    errors = []
    pj = src / "plugin.json"
    if not pj.exists():
        return ["plugin.json is missing from the plugin folder root"], {}
    meta = json.loads(pj.read_text(encoding="utf-8"))
    if not meta.get("name"):
        errors.append("plugin.json has no name")
    elif not NAME_RX.match(meta["name"]) or len(meta["name"]) > 64:
        errors.append("plugin name should be lowercase letters, digits and single hyphens")
    if len(meta.get("description", "")) > 1024:
        errors.append(f"plugin description is {len(meta['description'])} characters (max 1,024)")
    skills = sorted(p for p in (src / "skills").glob("*/SKILL.md")) if (src / "skills").is_dir() else []
    if not skills:
        errors.append("no skills/<name>/SKILL.md found (a plugin needs at least one skill or connector)")
    if len(skills) > 32:
        errors.append(f"{len(skills)} skills (max 32)")
    for s in skills:
        fm = front_matter(s.read_text(encoding="utf-8"))
        rel = s.relative_to(src).as_posix()
        if not fm:
            errors.append(f"{rel}: no YAML front matter")
            continue
        n, d = fm.get("name", ""), fm.get("description", "")
        if not (1 <= len(n) <= 64 and NAME_RX.match(n)):
            errors.append(f"{rel}: invalid skill name {n!r}")
        if n != s.parent.name:
            errors.append(f"{rel}: skill name {n!r} should match its folder {s.parent.name!r}")
        if not d or len(d) > 1024:
            errors.append(f"{rel}: description must be 1 to 1,024 characters (is {len(d)})")
    files = [p for p in src.rglob("*") if p.is_file()]
    size = sum(p.stat().st_size for p in files)
    if len(files) > 1000:
        errors.append(f"{len(files)} files (max 1,000)")
    if size > 20 * 1024 * 1024:
        errors.append(f"{size} bytes (max 20 MB)")
    return errors, {"name": meta.get("name"), "skills": [s.parent.name for s in skills], "files": len(files), "bytes": size}


def build(src=SRC, dest=None):
    errors, info = check(src)
    if errors:
        return errors, info
    dest = Path(dest) if dest else ROOT / "dist" / f"{info['name']}-plugin.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted((p for p in src.rglob("*") if p.is_file()), key=lambda p: p.relative_to(src).as_posix()):
            zi = zipfile.ZipInfo(p.relative_to(src).as_posix(), (2026, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            z.writestr(zi, p.read_bytes())
    info["zip"] = str(dest)
    info["sha256"] = hashlib.sha256(dest.read_bytes()).hexdigest()
    return [], info


def main():
    errors, info = build()
    if errors:
        print("Plugin folder has problems:")
        for e in errors:
            print("  -", e)
        return 1
    print(f"Built {info['zip']}  ({info['files']} files, skills: {', '.join(info['skills'])})\nsha256 {info['sha256']}")
    print("Upload it with Plugins > Add custom > Upload, or import the perplexity-plugin folder URL from GitHub.")
    print("Then add the local server by hand: see perplexity-plugin/README.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
