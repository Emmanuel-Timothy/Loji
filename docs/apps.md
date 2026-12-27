# Opening and using apps

"Open Notepad and write my shopping list" works in the chat window and on Telegram.
Hermes picks the steps, `loji/apps.py` carries them out and decides what is allowed.

## Choose the apps
Press **Choose her apps** in the control window. It opens `apps.yaml` in Notepad:
```yaml
apps:
  - name: Spotify          # exactly as in the Start menu
  - name: Google Chrome
    use: false             # open only
```
Save, and it counts from the next message. The comments in the file explain every setting.
Notepad, Calculator and Paint are on it from the start.

## What she asks first
The Approve / Deny step you know from the chat window and Telegram appears before:
- clicking anything that sends, posts, deletes, buys, installs, confirms, closes and so on
  (English, Indonesian and Chinese labels), or a button without a name
- pressing Enter, unless the app has `ask_before_enter: false`
- changing a text that was already open. In Notepad she writes on a new page instead, unless you ask her
  to add to the open one
- closing an app

She does it only if the window is still the one you approved. A label this list doesn't know
is clicked without asking, so keep apps where a wrong click is expensive on `use: false`.

## What she never does
- open anything outside the list, or a terminal, script or registry editor even if listed
- use File Explorer or a code editor (open only: they have a command line inside)
- type into password fields
- type when another window is in front. In Notepad she doesn't use the keyboard at all: the text goes
  straight onto her own page
- press Enter after text that came out wrong: she reads it back first

## What to expect
Her model can't see pictures. She reads the names Windows gives to buttons and fields.
- Good: Notepad, Calculator, Settings-like apps, most Office-style programs.
- Mixed: Spotify, Discord and other web-based apps. `args: --force-renderer-accessibility` helps.
- Open only: games, and anything that draws its own screen.
- Programs running as administrator can't be controlled, and neither can a locked PC.
- An 8B model handles short jobs of a few steps. Long ones go wrong, so ask for one thing at a time.
- Outside Notepad she uses your real mouse focus and keyboard: don't type while she is working.

## Why not Hermes's own computer_use
It asks for approval per kind of action (all clicks, all typing), not per app, so one "always"
would cover every program, and it would sit next to a much bigger tool set than an 8B model handles well.
[Docs](https://hermesagent.com/docs/user-guide/features/computer-use)

## Check it
```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_apps.py tests/test_winui.py
```
`test_winui.py` really opens Notepad and Calculator, so it runs only with `$env:LOJI_UI_TESTS = "1"`.
