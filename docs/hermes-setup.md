# M3: Hermes Agent as Loji's tool backend (Windows)

Loji's core stays the only thing clients talk to. When `agent.enabled: true`,
`POST /chat` hands the turn to Hermes Agent's API server, which can search the
web and read system info, then Loji strips the emotion tag and stores history.

```
avatar / Telegram / LAN ──► Loji core :8765 ──► Hermes API server :8642 ──► Ollama :11434 (qwen3:8b)
                                │                    ├─ web_search
                                │                    └─ MCP loji_sysinfo (read-only, loji/sysinfo.py)
                                └─ SQLite history, facts, pending approvals
```

Hermes docs: <https://hermesagent.com/docs/user-guide/features/api-server>

## 1. Give Ollama a bigger context (once)
Hermes's system prompt is large; Ollama's 4096 default truncates it.
```powershell
setx OLLAMA_CONTEXT_LENGTH 16384
```
Quit Ollama from the tray icon and start it again. Keep `model.num_ctx` in
Loji's `config.yaml` at the same value so both share one loaded model.
After a reply, `ollama ps` should show `100% GPU`, CONTEXT `16384`. If it
spills to CPU, use 12288 in both places.

## 2. Install Hermes and point it at Ollama
```powershell
ollama launch hermes
```
(installs Hermes if needed and sets provider `http://127.0.0.1:11434/v1`, model `qwen3:8b`).
Alternative: `iex (irm https://hermes-agent.nousresearch.com/install.ps1)` then `hermes setup`
-> More providers -> Custom endpoint -> `http://127.0.0.1:11434/v1`, blank key.

## 3. Turn on the API server with a key
Run in your Loji folder:
```powershell
$key = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
Add-Content "$env:LOCALAPPDATA\hermes\.env" "API_SERVER_ENABLED=true"
Add-Content "$env:LOCALAPPDATA\hermes\.env" "API_SERVER_KEY=$key"
Add-Content .\.env "HERMES_API_KEY=$key"
```
(If `%LOCALAPPDATA%\hermes` doesn't exist, your Hermes home is `~\.hermes` or whatever `HERMES_HOME` points to.)
Hermes binds to 127.0.0.1:8642 by default. Do not change API_SERVER_HOST.

## 4. Safety: ask before anything dangerous
```powershell
hermes config set approvals.mode manual
```
`manual` = every dangerous command waits for approval (Loji shows it as
`pending_action`). Unanswered approvals are denied after 300 s (fail-closed).

## 5. Pick the tools for the API server
```powershell
hermes tools
```
Choose the **API server** platform and enable only:
- **web** (`web_search`, `web_extract`). When asked for a backend, Tavily works without a key; a free Brave key (`BRAVE_SEARCH_API_KEY`) or a local SearXNG (`SEARXNG_URL`) also work.

Disable: terminal, file, code_execution, browser, delegation, cronjob,
computer_use, memory (Loji keeps memory itself).

## 6. Add the system-info MCP server (read-only)
```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
$script = (Resolve-Path .\loji\sysinfo.py).Path
hermes mcp add loji_sysinfo --command $py --args $script
hermes mcp test loji_sysinfo
```
Tools: `get_system_status` (time, OS, uptime, CPU, RAM, disks, GPU/VRAM, battery)
and `get_top_processes`. If `hermes tools` lists `mcp-loji_sysinfo` for the
API server platform, make sure it is enabled.

## 7. Start Hermes, check tools
```powershell
hermes gateway
```
Second window:
```powershell
$key = (Select-String -Path .\.env -Pattern '^HERMES_API_KEY=(.+)').Matches[0].Groups[1].Value   # from the Loji folder
$h = @{ Authorization = "Bearer $key" }
irm http://127.0.0.1:8642/health
(irm http://127.0.0.1:8642/v1/toolsets -Headers $h) | ConvertTo-Json -Depth 5
```
Only web and loji_sysinfo should show as enabled. If terminal or file are
still on, go back to step 5.
