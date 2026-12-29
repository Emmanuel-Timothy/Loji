# Security checks

Loji can look at suspicious things and at your PC. She only looks: nothing is opened, visited, run,
deleted or changed, and nothing leaves the PC. Works in the chat window and on Telegram, not on Discord.
There is nothing to install or set up in Hermes.

## "Is this safe?"
Send a link, file, screenshot, message, script or log and ask "is this safe?", "ini aman gak?" or "这个安全吗？".
You can also ask right after sending it. The report goes under her answer.

| You send | She looks for |
|---|---|
| Link | fake names (`paypa1.com`), a hidden real address, shorteners, downloads, links that say one thing and go to another |
| Message or `.eml` | requests for codes, pressure, prizes, "new number" tricks, a sender who isn't who they claim to be |
| Script or command | download-and-run, hidden commands (decoded for you), switching off the antivirus, stealing passwords, wiping |
| Log | password guessing and whether it worked, web attacks, Windows events such as a cleared log |
| File | your antivirus's opinion, false file names, macros, scripts in PDFs, programs inside a zip |

If a file looks dangerous she says so even when you didn't ask.

## "Check my PC"
Antivirus, firewall, Windows updates, startup programs and scheduled tasks, open ports, admin prompt (UAC), Remote Desktop,
SMB1, Secure Boot, drive encryption and the hosts file. It takes up to about half a minute, or longer if Windows is busy.
The control window's switch turns this one off. Without Loji: `.\.venv\Scripts\python.exe -m loji.checkup`

## What to know
- "No warning signs" is not "safe". New tricks and well-made malware can pass.
- The report is written by `loji/safety.py` and `loji/checkup.py`, not by the model. She only adds a short comment above it, and
  any "it's safe" in that comment is removed. These answers use no tools, so she can't open the bad link.
- What Windows won't tell a normal user is listed as "couldn't check".
- The antivirus is asked through Windows (AMSI), in memory. If Defender's cloud protection is on, it may ask Microsoft about a file,
  as it does for every download.
- The report is saved in the chat history. On Telegram it passes through Telegram's servers, like every message there.
- The report follows the language of your question. The Indonesian and Chinese lines are in `loji/report_language.py`.
