"""Speak the synthetic child's moments aloud with Kokoro, so the audio front end can be tested end to end.

    python tools/make_synthetic_audio.py DEMO_DIR [--voice af_bella] [--pitch 1.12] [--limit N]

Reads DEMO_DIR/answer_key.json (each moment's clean spoken form) and writes DEMO_DIR/family/audio/<id>.wav plus
DEMO_DIR/family/moments_audio.jsonl, a copy of moments.jsonl without the transcriptions, pointing at the clips.
Importing that file makes IHearU transcribe the clips itself.

Kokoro-82M is Apache-2.0 (hexgrad/Kokoro-82M on Hugging Face). Its voices are adult voices; to sound younger the
clip is pitched up a little by resampling (1.12x, about 2 semitones; more than that made the recogniser mishear far
more in testing, so the voice is only slightly younger-sounding). This is a rough stand-in for a child, clearly labelled as synthetic: text-to-speech
trained on typical adult speech smooths away much of what makes real children hard to understand, so results on
these clips are an upper bound.

Needs: pip install kokoro  (in addition to requirements-audio.txt). This is a development tool, not part of IHearU.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ihearu import phonology as P  # noqa: E402

KOKORO = {"e": "A", "o": "O", "aɪ": "I", "aʊ": "W", "ɔɪ": "Y", "r": "ɹ", "g": "ɡ", "tʃ": "ʧ", "dʒ": "ʤ", "ɝ": "ɜɹ"}
TRIM_MS = 60            # Kokoro starts each clip with a short vowel-like sound; drop it
KOKORO_SR = 24000


def to_kokoro(form: str) -> str:
    out = []
    for i, syl in enumerate(P.parse(form)):
        if syl["stress"]:
            out.append("ˈ")
        out.extend(KOKORO.get(p, p) for p in syl["phones"])
    return "".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("demo")
    ap.add_argument("--voice", default="af_bella")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--pitch", type=float, default=1.12)
    ap.add_argument("--limit", type=int)
    a = ap.parse_args(argv)
    import numpy as np
    import soundfile as sf
    import torch
    from huggingface_hub import hf_hub_download
    from kokoro import KModel

    demo = Path(a.demo)
    key = json.loads((demo / "answer_key.json").read_text(encoding="utf-8"))
    fam = demo / "family"
    (fam / "audio").mkdir(exist_ok=True)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = KModel(repo_id="hexgrad/Kokoro-82M").to(dev).eval()
    pack = torch.load(hf_hub_download("hexgrad/Kokoro-82M", f"voices/{a.voice}.pt"), weights_only=True)
    missing = set()
    moments = [json.loads(l) for l in (fam / "moments.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if a.limit:
        moments = moments[:a.limit]
    out_lines = []
    for m in moments:
        ps = to_kokoro(key["moments"][m["id"]]["spoken_form"])
        ps = "".join(c for c in ps if (c in model.vocab) or missing.add(c))
        ref = pack[min(len(ps), len(pack)) - 1].to(dev)
        with torch.no_grad():
            wav = model(ps, ref, a.speed).float().cpu().numpy()
        wav = wav[int(TRIM_MS / 1000 * KOKORO_SR):]
        n = int(len(wav) / a.pitch)
        wav = np.interp(np.linspace(0, len(wav) - 1, n), np.arange(len(wav)), wav).astype("float32")
        wav = np.concatenate([np.zeros(int(0.15 * KOKORO_SR), "float32"), wav, np.zeros(int(0.15 * KOKORO_SR), "float32")])
        sf.write(fam / "audio" / f"{m['id']}.wav", wav, KOKORO_SR)
        rec = {k: v for k, v in m.items() if k != "child_said"}
        rec["audio"] = f"audio/{m['id']}.wav"
        out_lines.append(json.dumps(rec, ensure_ascii=False))
    (fam / "moments_audio.jsonl").write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"Wrote {len(out_lines)} clips to {fam / 'audio'} and {fam / 'moments_audio.jsonl'}"
          + (f"; symbols Kokoro doesn't know, dropped: {sorted(missing)}" if missing else ""))


if __name__ == "__main__":
    main()
