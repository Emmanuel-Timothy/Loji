# Files and pictures

Send them from the chat window (**+** button, or Ctrl+V) or from Telegram or Discord (picture, album or file, with
the question as the caption). A file without a question works too; ask afterwards.

| Kind | How she reads it |
|---|---|
| Pictures: PNG, JPEG, WebP, GIF (first frame), BMP | a small vision model describes them and copies their text |
| PDF | its text; up to 4 scanned pages go through the vision model |
| Word `.docx`, Excel `.xlsx`, PowerPoint `.pptx` | text and tables, not the pictures inside |
| Text, code, CSV, JSON, logs... | as they are |

Not supported: old `.doc`/`.xls`/`.ppt`, ZIP, HEIC, audio, video, and PDFs with a password.

Limits: 20 MB per file (Telegram's own limit for bots), 10 files and 40 MB per message.

## Setup (once, a 3 to 4 GB download)
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
ollama pull qwen3-vl:4b-instruct
```
Needs Ollama 0.12.7 or newer. Without the model, files still work and pictures get a message with this command.
Then restart Loji.

## How it works
Her main model (`qwen3:8b`) can't see, so `qwen3-vl:4b-instruct` looks at the picture first and writes
down what is there, and the main model answers from that. Her personality, memory and tools stay the same.
Measured on the 12 GB RTX 5070 Ti laptop: 7-12 s for a picture, under 1 s for a file, and about 40 s for a
first picture that also had to load the models. Together they peak at 11.9 of 12.2 GB, so the vision model
leaves the GPU right after the last picture. With a game open, pictures may be slower.

- Long files: she gets the beginning plus the parts that share words with your question
  (`attachments.max_tokens`), and is told how much she sees. For a long document, ask specific questions.
- Follow-ups work while the message is in her recent history (`memory.history_messages`). For a picture
  she remembers the description, not the picture: for a detail it lacks, send it again with the question.
- Only the extracted text is saved, in `data/loji.db`. The files themselves are not. Clearing the history
  removes it.
- Reading happens on this PC. Anything sent through Telegram or Discord also passes through their servers.
  With the internet switch on, she is told not to put private file content into web searches.

To ask about many documents, or the same ones again and again, put them in her library: [library.md](library.md).

Settings: `attachments:` in `config.yaml`. An empty `vision_model` turns pictures off.
