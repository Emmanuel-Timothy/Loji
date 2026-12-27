# Voice

Loji reads her replies out loud and understands you when you talk, in English, Indonesian and Chinese.
Everything runs offline on the CPU, so the graphics card stays free for the language model.

| Job | Model | Runs in |
|---|---|---|
| English and Indonesian voice | Supertonic 3 (int8) | the core |
| Chinese voice | Matcha zh-en, because Supertonic has no Chinese | the core |
| Understanding you | Whisper small (int8), limited to the three languages | the core |
| Noticing when you stop talking | Silero VAD | the chat window |

All four run on one library, [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx). Each model loads on
first use and then stays in memory. Her Chinese voice is a different person from her main voice, and the main voice says the English words in it.

## Set up once
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```
Start Loji, then press **Get voice** in the chat window. It tells you the download size; press it again to
start. The files go to `data/voice/`. An interrupted download continues where it stopped.
Same thing without the window: `python -m loji.voice install`.

## Chat window
- **Talk** or **F3**: she listens until you pause for a second, then answers. Press it again (**Done**) to stop early.
- **Voice on / Voice off**: whether she reads replies out loud. The control window has the same switch.
- **Esc**: hush, or stop listening.

The microphone is only open between Talk and the end of your sentence, and recordings are never saved.
Actions that need your approval still need the Approve button.

## Telegram
Send a voice message. She shows what she understood (🎤), answers in text, and sends a voice message too.
You can also just type "send me a voice note". `/voice on` makes her always answer with voice, `/voice auto`
(the default) when you send or ask for a voice message, `/voice off` only when you type that you want one. Bots can't take live calls. Voice messages pass through Telegram's servers, like any message there.

## Discord
The same in direct messages from your accounts: send a voice message, or type that you want one ([discord.md](discord.md)).

## Choosing her voice
```powershell
.\.venv\Scripts\python.exe -m loji.voice samples
```
writes the five female voices, in English and Indonesian, to `data/voice/samples/`. `samples 1.2 1.4` writes them
with a higher, cuter pitch. Put the number and pitch you like in `config.yaml` under `voice:` (`speaker` and
`pitch`), then restart the core. `speed`, `chinese_speed`, `chinese_pitch` and `threads` are there too.

## API
| Method | Path | |
|---|---|---|
| GET | `/voice` | installed, installing, progress, error (`?size=true` adds the download size) |
| POST | `/voice/install` | start the download |
| POST | `/voice/speak` | `{"text", "part": null, "format": "wav"}`: audio; `part` = one sentence, 204 past the last |
| POST | `/voice/listen` | body = WAV or OGG/Opus recording, returns `{"text", "language"}` |

## If something is off
- No sound: check the default output device in Windows sound settings. The chat shows the error.
- "can't use the microphone": Windows Settings > Privacy & security > Microphone > let desktop apps use it.
- `python -m loji.voice check` says a sentence in each language, listens to it, and shows the times.
- She mishears you: move closer to the mic, or type.
- "damaged" voice files: delete `data/voice` and press Get voice again.

Licences: Supertonic 3 weights OpenRAIL-M, Matcha zh-en Apache 2.0, Whisper and Silero MIT.
