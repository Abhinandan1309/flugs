"""What each model family needs from us, taken from its makers' own files.

DeepSeek V4.1 (model repo: chat_template.jinja, inference/image_processor.py; api-docs.deepseek.com):
thinks unless told not to, and cuts pictures into blocks of 42 pixels, at most 1024 of them.
Kimi K3.1 Pro (platform.kimi.ai, preprocessor_config.json): always thinks, at “max” unless told otherwise,
and cuts pictures into blocks of 28 pixels.
"""
from __future__ import annotations

import re

KIMI = re.compile(r"kimi|moonshot|\bk3\b")
BLOCK = 42  # DeepSeek: patches of 14 pixels, joined 3 by 3
BOTH = 84  # fits Kimi's 28 as well
MOST_TOKENS = 1024  # DeepSeek shrinks a picture that needs more, which blurs small text

VLLM_OFF = {"chat_template_kwargs": {"thinking": False}}
ENABLE_OFF = {"chat_template_kwargs": {"enable_thinking": False}}
def thinks(extra: dict) -> bool:
    """Whether the model thinks before every reply with these settings."""
    kwargs, switch = extra.get("chat_template_kwargs"), extra.get("thinking")
    return isinstance(kwargs, dict) and kwargs.get("thinking") is True or isinstance(switch, dict) and switch.get("type") == "enabled"


DEEPSEEK_API_OFF = {"thinking": {"type": "disabled"}}
EFFORT_NONE = {"reasoning_effort": "none"}
EFFORT_LOW = {"reasoning_effort": "low"}
ROUTER_OFF = {"reasoning": {"effort": "none"}}  # openrouter.ai/docs, the same for every model that can stop
ROUTER_LOW = {"reasoning": {"effort": "low"}}


def quick_options(model: str) -> list[dict]:
    """Ways to stop a model thinking, or to make it think as little as it can. The likeliest comes first."""
    if KIMI.search(model.lower()):
        return [EFFORT_LOW, {}]
    return [VLLM_OFF, ENABLE_OFF, DEEPSEEK_API_OFF, EFFORT_NONE, EFFORT_LOW, {}]


def fit(extra: dict, model: str) -> dict:
    """The saved options, put the way this model takes them, so that switching models needs only a new name.
    Kimi can't stop thinking, only think less, and takes a word for how much. DeepSeek can stop."""
    name, kwargs = model.lower(), extra.get("chat_template_kwargs")
    if KIMI.search(name) and isinstance(kwargs, dict) and kwargs.get("thinking") is False:
        rest = {k: v for k, v in kwargs.items() if k not in ("thinking", "reasoning_effort")}
        others = {k: v for k, v in extra.items() if k != "chat_template_kwargs"}
        return {**EFFORT_LOW, **others, **({"chat_template_kwargs": rest} if rest else {})}
    if "deepseek" in name and extra == EFFORT_LOW:
        return VLLM_OFF
    return extra


def careful(extra: dict) -> dict | None:
    """The same request, but with a little thought first, for when the quick way isn't working.
    None if these options don't say how."""
    kwargs = extra.get("chat_template_kwargs")
    if isinstance(kwargs, dict):
        if kwargs.get("thinking") is False:
            return {**extra, "chat_template_kwargs": {**kwargs, "thinking": True, "reasoning_effort": 25}}
        if kwargs.get("enable_thinking") is False:
            return {**extra, "chat_template_kwargs": {**kwargs, "enable_thinking": True}}
    if extra.get("reasoning") == {"effort": "none"}:
        return {**extra, **ROUTER_LOW}
    if extra.get("reasoning") == {"effort": "low"}:
        return {**extra, "reasoning": {"effort": "high"}}
    if extra.get("thinking") == {"type": "disabled"}:
        return {**extra, "thinking": {"type": "enabled"}, "reasoning_effort": "low"}
    if extra.get("reasoning_effort") == "none":
        return {**extra, "reasoning_effort": "low"}
    if extra.get("reasoning_effort") == "low":
        return {**extra, "reasoning_effort": "high"}
    return None


def tokens(width: int, height: int) -> int:
    """What a picture costs DeepSeek."""
    return -(-height // BLOCK) * (-(-width // BLOCK) + 1) + 2


def picture_size(width: int, height: int, limit: int) -> tuple[int, int]:
    """The largest size, up to `limit` wide, that a model cuts into whole blocks without resizing or padding it.
    Points are given in thousandths of the picture, so a slight stretch doesn't move them."""
    best = None
    for w in range(min(limit, max(width, BOTH)) // BOTH * BOTH, 0, -BOTH):
        exact = w * height / width
        for unit in (BOTH, BLOCK):
            h = max(unit, round(exact / unit) * unit)
            if tokens(w, h) <= MOST_TOKENS:
                stretch = abs(h / exact - 1)
                if stretch <= 0.03:
                    return w, h
                best = best or (w, h)
    return best or (BOTH, BOTH)


def room(model: str, tokens: int) -> int:
    """How long a reply may get. Kimi always thinks first, and its thoughts count too, so a long one could leave no room to act."""
    return tokens * 4 if KIMI.search(model.lower()) else tokens


def _number(value: object) -> bool:
    return type(value) in (int, float)


def moved(action: dict, across, down) -> dict:
    """The same action with every place in it put through `across` and `down`."""
    out = dict(action)
    for name, turn in (("x", across), ("to_x", across), ("y", down), ("to_y", down)):
        if _number(out.get(name)):
            out[name] = turn(out[name])
    place = lambda p: [across(p[0]), down(p[1])] if isinstance(p, list) and len(p) == 2 and all(map(_number, p)) else p  # noqa: E731
    pairs = out.get("points")
    if isinstance(pairs, list) and pairs and all(isinstance(p, list) and len(p) == 2 and all(map(_number, p)) for p in pairs):
        out["points"] = [place(p) for p in pairs]
    for name in ("also", "not"):
        if isinstance(more := out.get(name), list) and more:
            out[name] = [place(p) for p in (more if isinstance(more[0], list) else [more])]
    area = out.get("area")
    if isinstance(area, list) and len(area) == 4 and all(map(_number, area)):
        out["area"] = [turn(v) for v, turn in zip(area, (across, down, across, down))]
    return out


def from_pixels(action: dict, size: tuple[int, int]) -> dict:
    """The same action with its places in thousandths of the picture, for a model that gives them in the picture's pixels,
    as Kimi's own computer-use agent does."""
    kx, ky = 1000 / size[0], 1000 / size[1]
    return moved(action, lambda x: round(x * kx, 2), lambda y: round(y * ky, 2))


MARKS = re.compile(r"<(?=[｜|])|<(?=/?think>)|｜(?=DSML)", re.I)


def plain(text: str) -> str:
    """Words from the screen must not pass for the marks that separate a model's own messages and thoughts. Some servers take
    any text that spells one for the real mark."""
    return MARKS.sub(lambda m: m[0] + " ", text)
