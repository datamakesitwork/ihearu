"""Audio front end: a speech clip becomes phonetic symbols, on the GPU when there is one.

Optional. It needs `pip install -r requirements-audio.txt` (PyTorch, Transformers, soundfile). The rest of IHearU
works without it, on moments that are already transcribed.

The recogniser is Meta's wav2vec2 phoneme model (facebook/wav2vec2-lv-60-espeak-cv-ft, Apache-2.0). It is
downloaded once, on purpose, with `python -m ihearu download-models`. After that IHearU only ever loads it from
the local cache (local_files_only), so recognising speech never touches the network. It writes
sounds as phonetic symbols rather than English words, so it does not "correct" a child's own words into wrong
adult ones. Its symbols are mapped onto IHearU's smaller set of English sounds.

No voiceprints: the model turns sound into symbols; nothing identifies who is speaking.
"""
from __future__ import annotations

import json

from . import phonology as P

MODEL_ID = "facebook/wav2vec2-lv-60-espeak-cv-ft"
TARGET_SR = 16000

MAP = {
    "ɹ": "r", "ɻ": "r", "ʁ": "r", "ʀ": "r", "r": "r", "ɾ": "t", "ɐ": "ə", "ᵻ": "ɪ", "ɨ": "ɪ", "ɜ": "ɝ", "ɚ": "ɚ",
    "oʊ": "o", "əʊ": "o", "eɪ": "e", "ɡ": "g", "ɫ": "l", "x": "k", "ç": "h", "ɒ": "ɑ", "a": "æ", "aː": "ɑ",
    "y": "i", "ø": "ɛ", "œ": "ɛ", "ɯ": "u", "ʉ": "u", "ɘ": "ə", "ɵ": "o", "ɲ": "n", "ɳ": "n", "ɴ": "ŋ", "β": "b",
    "ɸ": "f", "ʂ": "ʃ", "ʐ": "ʒ", "ɕ": "ʃ", "ʑ": "ʒ", "tɕ": "tʃ", "dʑ": "dʒ", "ts": "t s", "dz": "d z", "c": "k",
    "ɟ": "g", "ʎ": "l", "ʋ": "v", "ɣ": "g", "ħ": "h", "ɦ": "h", "ʔ": "", "ɑ̃": "ɑ", "ɛ̃": "ɛ", "ɔ̃": "ɔ", "ʌ̃": "ʌ",
    "ɪ̈": "ɪ", "e": "e", "o": "o", "ɑ": "ɑ", "æ": "æ", "ʊ": "ʊ", "ɔ": "ɔ", "ə": "ə", "ʌ": "ʌ", "ɛ": "ɛ", "ɪ": "ɪ",
    "i": "i", "u": "u", "aɪ": "aɪ", "aʊ": "aʊ", "ɔɪ": "ɔɪ", "tʃ": "tʃ", "dʒ": "dʒ", "w": "w", "j": "j",
}
STRIP = "ːˑˈˌ̩̯̃͡"


def to_inventory(token: str) -> list:
    """Map one recogniser symbol onto IHearU's sound set. Unknown symbols are dropped."""
    t = token.strip()
    if not t:
        return []
    for cand in (t, "".join(c for c in t if c not in STRIP)):
        if cand in MAP:
            return MAP[cand].split()
        if P.is_vowel(cand) or cand in P.CONS:
            return [cand]
    out = []
    for ch in "".join(c for c in t if c not in STRIP):
        if ch in MAP:
            out += MAP[ch].split()
        elif P.is_vowel(ch) or ch in P.CONS:
            out.append(ch)
    return out


def load_wav(path):
    import numpy as np
    import soundfile as sf
    audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if sr != TARGET_SR:
        n = int(round(len(audio) * TARGET_SR / sr))
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype("float32")
    return audio


def download(model_id=MODEL_ID):
    """The one deliberate network step: fetch the recogniser into the local Hugging Face cache."""
    from huggingface_hub import snapshot_download
    return snapshot_download(model_id)


class Recogniser:
    def __init__(self, model_id=MODEL_ID, device=None):
        import torch
        from huggingface_hub import hf_hub_download
        from transformers import AutoModelForCTC, Wav2Vec2FeatureExtractor
        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        try:
            self.model = AutoModelForCTC.from_pretrained(model_id, local_files_only=True).to(self.device).eval()
            self.fe = Wav2Vec2FeatureExtractor.from_pretrained(model_id, local_files_only=True)
            vocab_path = hf_hub_download(model_id, "vocab.json", local_files_only=True)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError("The speech model isn't on this computer yet. Run once: python -m ihearu download-models") from e
        with open(vocab_path, encoding="utf-8") as f:
            vocab = json.load(f)
        self.id2tok = {v: k for k, v in vocab.items()}
        self.blank = vocab.get("<pad>", 0)

    def raw(self, audio):
        inputs = self.fe(audio, sampling_rate=TARGET_SR, return_tensors="pt")
        with self.torch.no_grad():
            logits = self.model(inputs.input_values.to(self.device)).logits[0]
        ids = logits.argmax(-1).tolist()
        toks, prev = [], None
        for i in ids:
            if i != prev and i != self.blank:
                tok = self.id2tok.get(i, "")
                if not tok.startswith("<") and tok not in ("|", " "):
                    toks.append(tok)
            prev = i
        return toks

    def transcribe(self, path):
        """Return (IHearU phone string, the recogniser's own symbols)."""
        toks = self.raw(load_wav(path))
        phones = [p for t in toks for p in to_inventory(t)]
        return " ".join(phones), " ".join(toks)
