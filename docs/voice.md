# Voice

Loji reads her replies out loud and understands you when you talk, in English, Indonesian and Chinese.
Everything runs offline on the CPU, so the graphics card stays free for the language model.

| Job | Model | Runs in |
|---|---|---|
| English and Indonesian voice | Supertonic 3 (int8) | the core |
| Chinese voice | Matcha zh-en, because Supertonic has no Chinese | the core |
| Understanding you | Whisper small (int8), limited to the three languages | the core |
| Noticing when you stop talking | Silero VAD | the chat window |
| Hearing her name | Zipformer keyword model zh-en | the chat window, only with hands-free |
| Knowing your voice | CAM++ zh-en | the chat window, only with hands-free |

All of them run on one library, [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx). Each model loads on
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

Without hands-free, the microphone is only open between Talk and the end of your sentence. Recordings are never saved.
Actions that need your approval still need the Approve button.

## Hands-free
Press **Hands-free off** in the chat window (or **F4**) to turn it on. The first time it shows the size of one more
download (two small models); press again to start. It stays on the next time you open the window.

- **Say "Loji"**, with your question in the same breath or after the two soft notes. No key needed.
- **Talk over her** and she pauses, checks that you go on, then listens. Just "stop", "wait", "tunggu", "diam" or
  "别说了" hushes her without an answer. Saying her name stops her too. In the first seconds of her first reply she is
  still learning how she sounds in your room, so she may miss you then.
- **Anyone's voice / Only my voice**: press it and read three sentences, then she ignores other people and the TV.
  Press it again to forget your voice. Under 0.8 s of speech ("yes", "stop") can't be recognised and always gets through.

While it's on the microphone stays open, but nothing leaves this PC or is saved. A tiny model listens for her name;
whatever it misses is turned into text by the core once you pause, and dropped at once if it doesn't start with
"Loji". That costs a few seconds of CPU per sentence, so in a noisy room teach her your voice: then she only checks yours. Your voice is kept as a list of numbers in
`data/my_voice.json`. Voice ID is a convenience, not a lock: a recording of you can fool it. Actions that need
your approval still need the Approve button.

| Setting under `avatar:` | |
|---|---|
| `wake_threshold` | lower = she hears "Loji" more easily, but also by mistake |
| `voice_match` | higher = stricter about whose voice it is; lower it if she ignores you |

How it works: a 3 MB keyword model hears her name quickly, and Whisper double-checks what it missed; a Kalman filter subtracts what the speakers play from the
microphone (`clients/avatar/echo.py`); CAM++ compares voices. `python evals/handsfree_test.py` measures all three.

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
- Hands-free stops with "the microphone went silent": it was unplugged or switched. Press Hands-free again.
- "damaged" voice files: delete `data/voice` and press Get voice again.

Licences: Supertonic 3 weights OpenRAIL-M, Matcha zh-en Apache 2.0, Whisper and Silero MIT, CAM++ (3D-Speaker) Apache 2.0, wake word model (sherpa-onnx).
