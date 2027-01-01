# Avatar (M4)

Tkinter window with Loji's face and a chat box. It calls the core's `POST /chat`
and shows the `emotion` of each reply. Tkinter ships with the python.org
installer; the drawn styles also need Pillow (`pip install -r requirements.txt`). Without it
she shows the simple `face`.

## Run (Windows PowerShell)
```powershell
# window 1: the core
.\.venv\Scripts\python.exe -m loji
# window 2: the avatar
.\.venv\Scripts\python.exe -m clients.avatar
# no console window:
.\.venv\Scripts\pythonw.exe -m clients.avatar
```
Options: `--url http://127.0.0.1:8765`, `--session default`, `--topmost`,
`--renderer anime|redline|face|sprites`, `--sprites path\to\folder`. Defaults are in the
`avatar:` section of `config.yaml`.

Two styles: full colour and red line on black. Switch any time with **F2** or the button on the
picture; the choice is saved in `data/avatar.json` and wins over `renderer` in `config.yaml`
(`--renderer` wins over both).

Files and pictures: the **+** button, or Ctrl+V with a copied picture or file ([files.md](files.md)).

Keys: Enter = send, **F3 = talk to her, F4 = hands-free** ([voice.md](voice.md)), Esc = clear input and hush her, **F1 = emotion test panel** (every
emotion and state as a button, like the old test window), Ctrl+T = always on top.
Click her face to poke her.

## What she does
| State | When | Look |
|---|---|---|
| idle | nothing happening | breathing bob, random blinks |
| listening | you are typing | eyes on you, halo pulses |
| thinking | waiting for the reply | looks up, thinking dots, halo arc spins |
| speaking | reply types out | mouth moves with the text, the reply's emotion shows |
| error | core unreachable | X eyes, red halo, error line in the chat |

After speaking the emotion stays for `emotion_hold_seconds`, then eases back to
neutral. After `sleep_after_minutes` idle she gets sleepy; any key wakes her.
If a tool action needs approval, an Approve/Deny bar appears.

## Emotions
`neutral happy excited warm playful curious thinking confused surprised concerned sad annoyed flustered shy sleepy bored scared`
`love jealous pouty smug proud laughing crying angry amazed determined skeptical relieved nervous`

The list lives in `loji/persona.py` (`EMOTION_HINTS`) and each name has a face in
`clients/avatar/expressions.py`; a test fails if they drift apart. Compared with
the old test window: Worried is **concerned**, and Idle,
Listening, Thinking, Speaking and Error are states rather than emotions. If the
model writes a near word (`worried`, `furious`, `sulking`, `embarrassed`...) the core
maps it onto the list.

## Swapping the art (image or 3D later)
Everything visual sits behind `clients/avatar/renderers/base.py`:

```python
class Renderer(ABC):
    widget                      # the Tk widget to pack
    set_emotion(name)           # one of the emotions above
    set_state(state)            # idle | listening | thinking | speaking | error
    set_talk_level(0..1)        # mouth openness while speaking
    tick(dt)                    # called ~30x a second
```

Built in:
- `anime` (default): white-haired Loji in full colour, drawn in code (`renderers/anime.py`). Needs Pillow. Her head tilts a little with
  the emotion; the angles are in `TILT` in that file.
- `redline`: the same drawing as glowing red lines on black. Needs Pillow.
- `face`: drawn on a canvas, parameter-tweened (`expressions.py` holds the numbers per emotion).
- `sprites`: one image per emotion. Set `renderer: sprites` and `sprite_dir` in `config.yaml`.

Sprite folder (PNG or GIF, only `neutral.png` required, same canvas size for all):
```
neutral.png  happy.png  warm.png  sad.png ...      one per emotion
happy_talk.png                                    mouth-open frame while speaking (optional, per emotion)
happy_blink.png                                   eyes-closed frame (optional, per emotion)
listening.png  thinking.png  error.png            state frames (optional)
```
Missing emotions fall back to a related one (excited -> happy, concerned -> sad, ...)
and then to neutral, so a pack can start with a handful of images.
`pip install pillow` scales images to fit and cross-fades between emotions.

A 3D or Live2D avatar would be a third renderer: a class that forwards the same
four calls to the 3D app (for example over a local WebSocket) and registers in
`renderers/__init__.py`. The chat and state logic stay as they are.
Use original artwork for any pack.
