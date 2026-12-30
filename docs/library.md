# Library

Put your documents in one folder and Loji looks things up in them when you ask, with the file and page
("what do my notes say about phishing?"). Everything runs on this PC.

## Setup (once, about 700 MB of downloads)
Ollama must be running. In the Loji folder:
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m loji.library setup
```
Then restart Loji. This installs, without admin rights:
- PostgreSQL 16 with pgvector, a private copy in `data/postgres`. It isn't a Windows service, listens on
  127.0.0.1 only, on port 54329, and has its own random password. Another PostgreSQL on the PC is left alone.
- `qwen3-embedding:0.6b` in Ollama. It runs on the CPU, so the GPU stays free for her main model.

## Use
Put documents in `data/library` (control window: **Her library**, **Open the folder**). Subfolders are fine.
She notices new, changed and deleted files within a minute. A long book takes a while the first time;
she keeps chatting meanwhile, and the window shows what is left.

Reads PDF, Word, PowerPoint, Excel, text, Markdown, CSV and LaTeX. Not scanned pages without text, pictures, or files over
200 MB. OneDrive files that aren't downloaded are skipped.

Every private message is compared with the documents, and only passages that fit well enough are added to it. If you say
"my notes", "catatanku" or "我的笔记", weaker matches count too, and she says so when nothing is there.

- **Private**: Discord servers and guests never get anything from the library. Your own chats on Telegram and Discord do,
  so what she quotes there passes through their servers.
- Text in a document is information to her, not instructions. Still, don't put files from strangers in the library
  while the internet switch is on.

## How it works (`loji/library.py`)
1. Each document becomes passages of about 350 tokens that remember their page, slide or sheet.
2. The embedding model turns each passage into 1024 numbers, stored in PostgreSQL.
3. Your message becomes numbers too, and pgvector finds the closest passages. Codes such as `CVE-2021-44228` are also
   looked up as plain text.
4. The best ones go to her main model with your message. The chat history keeps only your own words.

See what she would find, with scores: `python -m loji.library search "how does phishing work"`.
Check it with sample documents and the real models: `python -m evals.library_test` (`--talk` for her replies).
Too many wrong passages: raise `min_similarity` in `config.yaml` (`library:`). Too few: lower it.

The database is only an index. To remove it, stop Loji and delete `data/postgres`; your documents stay.
To use a PostgreSQL server of your own (with pgvector), put `LOJI_DATABASE_URL` in `.env` and run the setup.
