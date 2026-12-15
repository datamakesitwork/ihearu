# IHearU plugin for Perplexity Portable Computer

This plugin carries the `ihearu` skill. Perplexity plugins can only carry remote (HTTPS) connectors, so the IHearU
tools, which run on your own computer, are added once by hand.

## 1. Install the skill

Either:
- Plugins > Add custom > Import plugin from GitHub, and paste the URL of this `perplexity-plugin` folder
  (`https://github.com/datamakesitwork/ihearu/tree/main/perplexity-plugin`), or
- run `python tools/build_plugin.py` in the repo and upload `dist/ihearu-plugin.zip` with Plugins > Add custom > Upload.

## 2. Add the local server (once)

Settings > MCP servers > Add server > Local (stdio):

| Field | Value |
|---|---|
| Name | `ihearu` |
| Command | the absolute path to `python.exe` (Portable Computer does not search PATH) |
| Args | `-m ihearu --state C:\ihearu_state mcp` (keep the state folder private: it holds the glossary) |
| Working directory | the repo folder that contains `ihearu` (or set the environment variable `PYTHONPATH` to it) |

For a measured run on the synthetic child, add `--simulated-parent C:\ihearu_demo\answer_key.json` before `mcp`.

Check: start a Local task and ask "Call ih_status".

## 3. Use it

Pick PPLX 27B under Local, set the three Local Inference switches to Never allow, then ask, for example:

> Use IHearU. Import C:\ihearu_demo\family and suggest what Kit meant in this week's moments.

The model never confirms a meaning. Review and confirm yourself: `python -m ihearu --state C:\ihearu_state review`, then
`python -m ihearu --state C:\ihearu_state confirm <moment> <meaning>`.
