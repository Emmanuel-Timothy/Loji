"""Emotion -> face parameters, shared by renderers.

EXPRESSIONS keys must cover loji.persona.EMOTIONS (a test checks this).
STATES are client-side activity states; "error" has its own face, the others
modify whatever emotion is showing.
"""
from __future__ import annotations

from dataclasses import dataclass, fields, replace

STATES = ("idle", "listening", "thinking", "speaking", "error")
Color = tuple[float, float, float]


@dataclass(frozen=True)
class Expression:
    eye_open: float = 1.0      # eye height multiplier
    eye_smile: float = 0.0     # 1 = closed ^ ^ crescent
    lid_drop: float = 0.0      # 0..1 upper lid closes
    lid_tilt: float = 0.0      # + lid lower on inner side (cross), - outer side (sad)
    wink: float = 0.0          # closes the right eye
    look_x: float = 0.0        # -1..1
    look_y: float = 0.0        # -1 up .. 1 down
    brow_y: float = 0.0        # + raised
    brow_tilt: float = 0.0     # + inner ends down (cross), - inner ends up (worried)
    brow_asym: float = 0.0     # + right brow higher
    mouth_curve: float = 0.2   # -1 frown .. 1 smile
    mouth_width: float = 1.0
    mouth_open: float = 0.0
    mouth_wavy: float = 0.0
    blush: float = 0.0
    ring: Color = (80, 200, 220)   # halo colour
    bob_speed: float = 1.0
    bob_amp: float = 1.0
    extras: tuple[str, ...] = ()   # sparkle question exclaim dots sweat tear vein zzz x_eyes


NUMERIC = tuple(f.name for f in fields(Expression) if f.name not in ("ring", "extras"))

E = Expression
EXPRESSIONS: dict[str, Expression] = {
    "neutral": E(),
    "happy": E(eye_smile=0.8, brow_y=0.3, mouth_curve=0.9, mouth_open=0.25, blush=0.25,
               ring=(255, 200, 90), bob_speed=1.4),
    "excited": E(eye_open=1.15, brow_y=0.6, mouth_curve=1.0, mouth_open=0.6, blush=0.35,
                 ring=(255, 150, 60), bob_speed=2.4, bob_amp=1.8, extras=("sparkle",)),
    "warm": E(eye_open=0.9, eye_smile=0.55, brow_y=0.15, brow_tilt=-0.2, mouth_curve=0.6,
              blush=0.4, ring=(255, 160, 175), bob_speed=0.8),
    "playful": E(eye_smile=0.3, wink=1.0, look_x=0.3, brow_asym=0.5, mouth_curve=0.75,
                 mouth_width=0.8, mouth_open=0.15, ring=(190, 120, 255), bob_speed=1.6),
    "curious": E(eye_open=1.1, look_x=0.5, look_y=-0.2, brow_y=0.45, brow_asym=0.4,
                 mouth_curve=0.15, mouth_width=0.5, mouth_open=0.1, ring=(90, 220, 160)),
    "thinking": E(lid_drop=0.1, look_x=0.6, look_y=-0.8, brow_y=0.2, brow_asym=0.35,
                  mouth_curve=-0.05, mouth_width=0.45, ring=(120, 160, 255), extras=("dots",)),
    "confused": E(look_x=-0.3, brow_tilt=-0.2, brow_asym=0.7, mouth_curve=-0.1,
                  mouth_width=0.6, mouth_wavy=0.6, ring=(210, 175, 95), extras=("question",)),
    "surprised": E(eye_open=1.3, brow_y=1.0, mouth_curve=0.0, mouth_width=0.4, mouth_open=0.8,
                   ring=(255, 240, 120), extras=("exclaim",)),
    "concerned": E(lid_tilt=-0.3, brow_y=0.3, brow_tilt=-0.8, mouth_curve=-0.35, mouth_width=0.7,
                   ring=(240, 170, 80), extras=("sweat",)),
    "sad": E(lid_drop=0.25, lid_tilt=-0.5, look_y=0.5, brow_tilt=-0.9, mouth_curve=-0.7,
             ring=(90, 120, 220), bob_speed=0.6, extras=("tear",)),
    "annoyed": E(lid_drop=0.45, lid_tilt=0.2, look_x=-0.5, brow_y=-0.2, brow_tilt=0.6,
                 mouth_curve=-0.25, mouth_width=0.55, ring=(230, 90, 70), extras=("vein",)),
    "flustered": E(eye_open=0.9, look_x=0.3, brow_y=0.3, brow_tilt=-0.6, mouth_open=0.15,
                   mouth_wavy=1.0, mouth_curve=0.1, blush=1.0, ring=(255, 120, 150),
                   bob_speed=2.6, bob_amp=0.6, extras=("sweat",)),
    "shy": E(lid_drop=0.3, look_x=0.6, look_y=0.6, brow_tilt=-0.4, mouth_curve=0.3,
             mouth_width=0.45, blush=0.7, ring=(255, 175, 205), bob_speed=0.8),
    "sleepy": E(lid_drop=0.75, look_y=0.3, brow_y=-0.2, mouth_curve=0.0, mouth_width=0.4,
                mouth_open=0.15, ring=(110, 110, 180), bob_speed=0.4, bob_amp=1.5, extras=("zzz",)),
    "bored": E(lid_drop=0.5, look_x=-0.6, look_y=0.1, brow_y=-0.1, mouth_curve=-0.1,
               mouth_width=0.6, ring=(140, 140, 140), bob_speed=0.5),
    "scared": E(eye_open=1.25, brow_y=0.7, brow_tilt=-1.0, mouth_curve=-0.4, mouth_open=0.35,
                mouth_wavy=0.7, ring=(170, 140, 255), bob_speed=5.0, bob_amp=0.6, extras=("sweat",)),
}
ERROR = E(brow_tilt=-0.5, mouth_curve=-0.3, mouth_wavy=0.8, mouth_width=0.6, ring=(220, 60, 60),
          extras=("x_eyes",))


def resolve(emotion: str, state: str) -> Expression:
    """Target face for an emotion in a given activity state."""
    if state == "error":
        return ERROR
    if state == "thinking":
        return EXPRESSIONS["thinking"]
    base = EXPRESSIONS.get(emotion, EXPRESSIONS["neutral"])
    if state == "listening":  # attentive: eyes on the user, a bit more open
        return replace(base, eye_open=min(base.eye_open + 0.1, 1.3), look_x=0.0, look_y=0.0,
                       brow_y=base.brow_y + 0.15, lid_drop=max(base.lid_drop - 0.2, 0.0))
    return base


def approach(cur: Expression, target: Expression, k: float) -> Expression:
    """Move cur toward target by fraction k (0..1). Extras switch to the target's."""
    if k >= 1.0:
        return target
    k = max(0.0, k)
    vals = {n: getattr(cur, n) + (getattr(target, n) - getattr(cur, n)) * k for n in NUMERIC}
    ring = tuple(c + (t - c) * k for c, t in zip(cur.ring, target.ring))
    return Expression(**vals, ring=ring, extras=target.extras)
