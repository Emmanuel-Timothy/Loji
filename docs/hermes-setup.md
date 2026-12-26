# M3: Hermes Agent as Loji's tool backend (Windows)

Loji's core stays the only thing clients talk to. When `agent.enabled: true`,
`POST /chat` hands the turn to Hermes Agent's API server, which can search the
web and read system info, then Loji strips the emotion tag and stores history.

```
avatar / Telegram / LAN ──► Loji core :8765 ──► Hermes API server :8642 ──► Ollama :11434 (qwen3-loji-agent = qwen3:8b)
                                │                    ├─ web_search
                                │                    ├─ MCP loji_sysinfo (read-only, loji/sysinfo.py)
                                │                    └─ MCP loji_apps (open and use listed apps, loji/apps.py)
                                └─ SQLite history, facts, pending approvals
```

Hermes docs: <https://hermesagent.com/docs/user-guide/features/api-server>

Checked against Hermes Agent 1.1.0 on Windows 11, RTX 5070 Ti Laptop (12 GB).

## Every day
`Loji.cmd` starts both ([control.md](control.md)). By hand, two PowerShell windows, Hermes first:
```powershell
hermes gateway
```
```powershell
.\.venv\Scripts\python.exe -m loji
```
If Hermes isn't running, Loji still answers, just without internet or PC status
(`used_tools: false` in the reply, and a warning in Loji's window).
To turn the internet off: untick the switch in the control window (applies right away),
or send `use_tools: false` with one message.

Tool turns use Qwen3's thinking mode, so expect about 4 s for small talk and
7-15 s for a search. The first reply after 5 idle minutes also loads the model.

## Setup from scratch

### 1. Install Hermes
Official installer from <https://hermesagent.com>. Skip sign-in, model provider,
Telegram and the background gateway service. Open a new PowerShell window afterwards.

### 2. Make the 16K model tag
Hermes calls Ollama's `/v1` API, which ignores a per-request `num_ctx` and would
load the model with 4096 tokens. A tag with the context baked in fixes that, uses no
extra disk, and shares one loaded copy with Loji's own `qwen3:8b` calls.
```powershell
"FROM qwen3:8b`nPARAMETER num_ctx 16384" | Out-File -Encoding ascii "$env:TEMP\Modelfile"
ollama create qwen3-loji-agent -f "$env:TEMP\Modelfile"
```
No need to set `OLLAMA_CONTEXT_LENGTH`.

### 3. Configure Hermes
```powershell
hermes config set model.provider custom
hermes config set model.base_url http://127.0.0.1:11434/v1
hermes config set model.default qwen3-loji-agent
hermes config set model.ollama_num_ctx 65536
hermes config set agent.reasoning_effort low
hermes config set tools.tool_search.enabled off
hermes config set web.extract_char_limit 4000
hermes config set approvals.mode manual
```
Why:
- `ollama_num_ctx 65536` is a workaround, not the real size. Hermes refuses to start
  a model under 64,000 tokens, and qwen3:8b tops out at 40,960. The model really runs
  at 16,384 (`ollama ps` shows it). Side effect: Hermes won't compact long
  conversations by itself, so keep `memory.history_messages` around 20.
- `reasoning_effort low` turns thinking on. Without it the model skipped the search
  in 3 of 10 test questions and answered from old memory; with it, 0 of 10. Hermes
  warns that the key is unknown, but it does read it.
- `tool_search off` gives the model the tools directly. With Hermes's default
  `tool_call` wrapper, qwen3:8b got the format wrong every time.

### 4. API server key
Run in the Loji folder, once (it writes the same key to both `.env` files):
```powershell
$key = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
Add-Content "$env:LOCALAPPDATA\hermes\.env" "`nAPI_SERVER_ENABLED=true`nAPI_SERVER_KEY=$key"
Add-Content .\.env "`nHERMES_API_KEY=$key"
```
It listens on 127.0.0.1:8642 only. Do not change `API_SERVER_HOST`.

### 5. System info, apps and the tool list
```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
hermes mcp add loji_sysinfo --command $py --args (Resolve-Path .\loji\sysinfo.py).Path
hermes mcp add loji_apps --command $py --args (Resolve-Path .\loji\apps.py).Path
hermes config set platform_toolsets.api_server '[\"web\",\"loji_sysinfo\",\"loji_apps\"]'
hermes tools disable mobile_device --platform api_server
hermes tools list --platform api_server
```
Only `web`, `loji_sysinfo` and `loji_apps` may be enabled. Terminal, files, code, browser,
computer_use and the rest stay off. What `loji_apps` may do: [apps.md](apps.md). These limits cover Loji only;
the `hermes` command itself keeps its own full tool set.

## Web search backend
No key needed: Hermes rotates through the free tiers of Exa, Parallel, Firecrawl and
Keenable. Those services see the search text, not your chat history. They have rate
limits; for your own backend run `hermes tools` (Brave free key, or a local SearXNG).

## If something is off
- `irm http://127.0.0.1:8642/health` should say `ok`.
- What she searched for: `Select-String "Web search via" "$env:LOCALAPPDATA\hermes\logs\agent.log" | Select -Last 5`
- `ollama ps` should show `100% GPU` and CONTEXT `16384`.
