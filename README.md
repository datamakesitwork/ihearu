# IHearU

*Every child has a language. This learns theirs.*

Many children with autism, apraxia, Down syndrome and other developmental differences say words in their own way. Parents
learn that language over years, but it stays in their heads: it doesn't reach the babysitter, the teacher or the ER nurse.
IHearU is a private, digital version of the "communication dictionary" speech therapists ask parents to keep, and it learns:

- **Glossary:** the family confirms what the child's sounds mean. Each entry keeps how the child says it, the meaning, the
  situation, and who confirmed it.
- **Decoder:** for a new sound, the local model suggests up to three likely meanings with reasons and confidence, or says
  "I don't know". A person confirms or corrects; the glossary grows.
- **Pattern notes:** plain-words notes on how the child changes sounds ("often leaves off the last sound"), so new words get
  easier to guess. They describe; they never compare a child with age norms.
- **Caregiver card:** a printable page of the child's words and how to help, for anyone looking after them.

Built for the Dell Pro Precision Ambassador hackathon (Perplexity Portable Computer, PPLX 27B running locally on a Dell Pro
Max T2). Nothing leaves the family's computer.

> **Status, v0.1:** built and tested on synthetic data, with an optional audio front end that writes recordings as phonetic
> symbols on the GPU. All data in this repo is synthetic: "Kit" is an invented child. It has not yet been run with PPLX 27B,
> so the results table is empty.

## What the local model does, and what code does

| Step | Who |
|---|---|
| Writing each recording as phonetic symbols (optional audio front end, on the GPU) | code: Meta's wav2vec2 phoneme model |
| Finding the glossary entries that sound most like a new sound, and how the family's words would sound in this child's way of speaking | code |
| Deciding what the sound most likely means, weighing those matches against the situation (activity, time, what the adult just said, what the child said earlier) and the child's habits, with a confidence and a reason, or abstaining | **PPLX 27B** |
| Choosing which moments are most worth asking the family about | **PPLX 27B** |
| Writing the pattern notes and the caregiver card | **PPLX 27B** |
| Confirming every meaning | a person: the parent, or the child where they can |

The model has no tool that confirms a meaning, and code rejects suggestions whose confidences don't make sense (above 1,
rising down the list, adding up to more than 1) and notes that judge the child ("delay", "disorder", "severe", age comparisons).

## Privacy and safety

- Recordings' transcriptions and the glossary stay in a local state folder. IHearU collects nothing and sends nothing: the
  package contains no networking code (a test checks that), and the speech model loads only from the local cache. The one
  network step is the deliberate `download-models` command. `python -m ihearu forget` deletes everything about the child.
- No voiceprints: IHearU compares what was said, not who said it.
- A family communication notebook, not a medical device: it doesn't diagnose, screen, assess or treat, and it supports speech
  therapists rather than replacing them. It never speaks for the child.
- No real children's recordings are used or published. The repo's test child is generated, with a hidden answer key.

## Install (Windows, Python 3.9 or later)

The core needs nothing beyond Python's standard library:

```powershell
git clone https://github.com/datamakesitwork/ihearu.git
cd ihearu
python -m unittest discover -s tests          # no GPU or Perplexity needed
```

### Optional: the audio front end (recordings to phonetic symbols on the GPU)

```powershell
python -m venv ..\ihearu-audio
..\ihearu-audio\Scripts\activate
pip install torch --index-url https://download.pytorch.org/whl/cu128     # CUDA 12.8 build, needed for RTX PRO 6000 (Blackwell)
pip install -r requirements-audio.txt
python -m ihearu download-models                                         # one time, about 1.2 GB: the only network step
```

The recogniser is Meta's `facebook/wav2vec2-lv-60-espeak-cv-ft` (Apache-2.0). After the one-time download IHearU loads it
only from the local cache, so transcribing never touches the network. It writes sounds as phonetic symbols rather than
English words, so it doesn't "correct" a child's own words into wrong adult ones. On this RTX PRO 6000 it loaded in about
5 seconds and transcribed short clips in about 0.15 seconds each after the first.

Add a recording of the child: `python -m ihearu add-recording clip.wav --activity meal --adult-said "Milk or juice?"`.
A family folder can also list clips (`"audio": "audio/M-0001.wav"` instead of `"child_said"`); `import --moments ...` then
transcribes them.

## Try it without a model

```powershell
python tools\make_synthetic_child.py C:\ihearu_demo
python tools\mock_agent.py C:\ihearu_demo\family C:\ihearu_demo\answer_key.json C:\ihearu_demo\state
```

`make_synthetic_child.py` invents Kit: a word list, 20 confirmed glossary entries, and a week of 126 recorded moments (what
the adult said, the activity, and how Kit's sounds were heard). Kit's words come from common children's sound patterns
applied with fixed probabilities, a few made-up "pet words", day-to-day inconsistency, recogniser-style errors, and some
babbling that means nothing. The answer key is written outside the family folder.

`mock_agent.py` is a scripted stand-in for the model (it prefers words the adult offered as a choice), used to test the
harness. **Its numbers say nothing about PPLX 27B.**

To test the audio path too, give Kit a voice and let IHearU transcribe the clips (needs the audio install plus
`pip install kokoro`, a development-only dependency):

```powershell
python tools\make_synthetic_audio.py C:\ihearu_demo
python -m ihearu --state C:\ihearu_demo\state_audio --simulated-parent C:\ihearu_demo\answer_key.json import C:\ihearu_demo\family --moments moments_audio.jsonl
```

Kokoro-82M (Apache-2.0) speaks Kit's forms in an adult voice pitched up slightly; the clips are synthetic and labelled so.

Harness numbers on the default synthetic week (stand-in agent, measured on this Dell workstation, 15 Dec 2026):

| | Right meaning first: code alone | Right meaning first: stand-in using the situation | Top 3 |
|---|---|---|---|
| Text path (simulated recogniser errors) | 68.6% | 82.2% | 93.2% |
| Audio path (Kokoro clips through wav2vec2) | 58.5% | 68.6% | 81.4% |

The recogniser hears Kokoro's clips with an average sound distance of 0.29 from what was spoken (0 is identical), against
0.09 for the text path's simulated errors. Real children will be harder still.

## Use it with Perplexity Portable Computer

1. Settings > Local Inference: PPLX 27B on; web search, connectors and cloud models set to Never allow.
2. Settings > MCP servers > Add server > Local (stdio): Command = full path to `python.exe`; Args =
   `-m ihearu --state C:\ihearu_demo\state mcp` (for a measured run on Kit, add `--simulated-parent C:\ihearu_demo\answer_key.json`
   before `mcp`); Working directory = this repo.
3. Import the `perplexity-plugin` folder (Plugins > Add custom > Import plugin from GitHub) or upload `dist/ihearu-plugin.zip`.
4. Ask: *Use IHearU. Import C:\ihearu_demo\family and suggest what Kit meant in this week's moments.*
5. Review and confirm as a person: `python -m ihearu --state C:\ihearu_demo\state review`, then `confirm <moment> <meaning>`.
   After a measured run: `python -m ihearu --state C:\ihearu_demo\state eval C:\ihearu_demo\answer_key.json`.

In a measured run the "simulated parent" answers each day's moments from the answer key once every moment of that day has a
suggestion, so the glossary grows day by day, as it would with a real family. Those confirmations are labelled as simulated.

## Proof that the run stayed local

```powershell
python tools\proof_of_local.py --state C:\ihearu_demo\state --label "IHearU run"
```

Start it before the task and press Enter when it finishes. It records GPU use, connections from the Perplexity, model-server
and Python processes to addresses outside the machine, the local model server's counters if exposed, and how many meanings
were suggested and confirmed, with SHA-256 hashes, plus a checklist for the screenshots a person takes (credits before and
after). The strongest evidence is a run with the network unplugged.

## Measured results (fill in from the T2)

| | Value |
|---|---|
| Right meaning first / in top 3 | TBD |
| Code-only baseline, first | TBD |
| Accuracy on day 1 → day 7 (glossary growing) | TBD |
| Correct "I don't know" on babbling | TBD |
| Pattern notes: patterns found / missed | TBD |
| Time per suggestion, credits used | TBD |

## Limits

- No published phone recogniser has been evaluated on young children's or impaired speech; expect more errors on real
  children than on the synthetic clips. There is no voice activity detection yet: each clip should hold one child turn.
- The synthetic child is built from rules, so accuracy on it is an upper bound on the reasoning, not a claim about real children.
- English only. The starter word list is about 130 everyday words; families add their own.
- The sound patterns are described, never scored against age norms.

## Layout

```
ihearu/             phonology.py (sounds, distances, children's sound patterns)  lexicon.py (starter word list)  audio.py (optional)
                    service.py (glossary, candidates, suggestions, confirmations, notes, card)  evalsuite.py  mcp_server.py
perplexity-plugin/  plugin.json  README.md  skills/ihearu/SKILL.md
tools/              make_synthetic_child.py  make_synthetic_audio.py  mock_agent.py  proof_of_local.py  build_plugin.py
tests/              test_ihearu.py
```

Apache-2.0. The core uses only the standard library; the audio front end uses PyTorch, Transformers and soundfile.
