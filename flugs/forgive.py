"""Models that know other tools slip into their habits: "action" instead of "do", ids as text, points as pairs.

What is meant is clear in those cases, so it is put into our own form instead of costing another reply.
Anything that could be read in two ways is left alone, and is then refused.
"""
from __future__ import annotations

import ast
import json
import re

OURS = {"click", "type", "key", "scroll", "capture", "find", "drag", "move", "open", "switch", "close", "place", "wait", "look",
        "watch", "note", "point", "draw", "clear", "style", "ask", "done", "say", "plan", "guide", "sort", "zoom", "read", "power", "hints", "called"}
ALIASES = {
    "left_click": "click", "leftclick": "click", "tap": "click", "press_button": "click",
    "double_click": "click", "doubleclick": "click", "right_click": "click", "rightclick": "click",
    "triple_click": "click", "middle_click": "click",
    "type_text": "type", "input": "type", "input_text": "type", "enter_text": "type", "write": "type",
    "press": "key", "hotkey": "key", "keypress": "key", "press_key": "key", "key_press": "key", "press_keys": "key", "keys": "key",
    "screenshot": "look", "take_screenshot": "look", "observe": "look",
    "tooltips": "hints", "read_hints": "hints", "hover_all": "hints", "name_icons": "called",
    "hover": "move", "mouse_move": "move", "move_mouse": "move",
    "open_app": "open", "launch": "open", "open_url": "open", "goto": "open", "navigate": "open",
    "sleep": "wait", "pause": "wait", "switch_window": "switch", "close_window": "close", "close_app": "close", "quit": "close",
    "checklist": "plan", "todo": "plan", "todo_write": "plan", "update_plan": "plan", "make_plan": "plan",
    "finish": "done", "finished": "done", "complete": "done", "terminate": "done", "answer": "done",
    "zoom_in": "zoom", 
    "drag_to": "drag", "left_click_drag": "drag", "ask_user": "ask", "question": "ask",
}
VERB_KEYS = ("do", "action", "name", "tool", "tool_name", "command", "type")
INSIDE = ("arguments", "args", "parameters", "params", "input", "action_input")
OTHER_NAMES = {
    "type": {"content": "text", "value": "text", "string": "text"},
    "key": {"key": "keys", "text": "keys", "shortcut": "keys", "combo": "keys", "value": "keys"},
    "open": {"app": "target", "name": "target", "url": "target", "text": "target", "application": "target", "path": "target", "file": "target", "folder": "target"},
    "wait": {"time": "seconds", "duration": "seconds", "amount": "seconds"},
    "watch": {"time": "seconds", "duration": "seconds"},
    "done": {"message": "text", "result": "text", "answer": "text", "summary": "text"},
    "ask": {"question": "text", "message": "text", "choices": "options"},
    "find": {"query": "text", "name": "text"},
    "note": {"message": "text", "content": "text"},
    "plan": {"items": "steps", "tasks": "steps", "todos": "steps", "completed": "done", "remember": "keep", "facts": "keep"},
    "switch": {"id": "window", "index": "window"},
    "close": {"id": "window", "index": "window"},
}
POINTS = ("coordinate", "coordinates", "position", "point", "location", "pos")
NUMBERS = ("x", "y", "to_x", "to_y", "amount", "seconds", "count", "repeat", "to", "window")
IDS = ("id", "to_id")
FIELDS = {"id", "x", "y", "text", "keys", "target", "amount", "coordinate", "seconds", "points", "element"}


def _number(value):
    if isinstance(value, str) and re.fullmatch(r"\s*-?\d+(?:\.\d+)?\s*", value):
        value = float(value) if "." in value else int(value)
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


SAYS = ("done", "say", "ask", "note")
PLANNED = ("done", "steps", "keep", "drop", "add", "undo")  # what a plan can hold
STRAY = re.compile(r':\s*-?\d+(?:\.\d+)?$')  # "id":17" has a quote too many
SHIFTED = re.compile(r'(\s*\{\s*"(?:do|action)"\s*:\s*"(\w+)")\s*:')  # {"do":"done":[1]}: one word was left out
INVOKE = re.compile(r'invoke\s+name\s*=\s*"(\w+)"(.*?)(?=<[^<>]*\binvoke\s+name|$)', re.S)
PARAMETER = re.compile(r'parameter\s+name\s*=\s*"(\w+)"[^>]*>(.*?)</', re.S)


def shifted(raw: str) -> list[dict]:
    """{"do":"done":[1],"text":"..."} runs two things together. A list says which steps of the plan are done, and a text is the
    answer to the user. For anything else, the value belongs to the action named just before it."""
    if not (m := SHIFTED.match(raw)):
        return []
    obj, verb = load("{" + f'"{m[2]}":' + raw[m.end():]), m[2].lower()
    if not isinstance(obj, dict):
        return []
    value, rest = obj.pop(m[2]), obj
    if verb in PLANNED and isinstance(value, (list, int)) and not isinstance(value, bool):
        text = rest.pop("text", None)
        plan = {"do": "plan", verb: value, **{k: v for k, v in rest.items() if k in PLANNED}}
        return [plan] + ([{"do": "done", "text": text}] if isinstance(text, str) and text.strip() else [])
    whole = action({m[2]: value})
    return [{**whole, **rest}] if whole else []


def invoked(text: str) -> list[dict]:
    """Some models fall back into the tool calls they were trained on, with the action inside."""
    out = []
    for m in INVOKE.finditer(text) if "invoke" in text else ():
        name, rest = m[1], m[2]
        if name == "do" and (inside := re.match(r"\s*:\s*(.*?\})", rest, re.S)):  # name="do":"drag","x":500}
            found = action(load('{"do":' + inside[1]))
        else:
            fields = {k: v.strip() for k, v in PARAMETER.findall(rest)}
            for k, v in fields.items():
                value = load(v) if v[:1] in '[{"' or re.fullmatch(r"-?\d+(?:\.\d+)?|true|false", v) else None
                fields[k] = v if value is None else value
            found = action({"do": name, **fields} if "do" not in fields else fields)
        if found is None or found.get("do") not in OURS:
            return []  # what follows would count on it
        out.append(found)
    return out


def load(raw: str) -> object:
    """JSON, or the same thing written as Python. None if it is neither."""
    try:
        return json.loads(raw, strict=False)
    except (ValueError, RecursionError):
        pass
    try:
        return ast.literal_eval(raw)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def action(obj: object) -> dict | None:
    """The action that is meant, in our own form. None if this isn't one."""
    if not isinstance(obj, dict):
        return None
    if isinstance(obj.get("function"), dict):
        obj = obj["function"]
    verb, rest = _verb(obj)
    if verb is None:
        return None
    rest = {k: v for k, v in rest.items() if v is not None}  # null means that it isn't given
    said = verb
    verb = ALIASES.get(verb, verb)
    for name, ours in OTHER_NAMES.get(verb, {}).items():
        if name in rest and ours not in rest:
            rest[ours] = rest.pop(name)
    if verb == "click":  # other models and tools say these in their own ways
        for name in ("clicks", "num_clicks", "click_count", "times"):
            if name in rest and "count" not in rest:
                rest["count"] = rest.pop(name)
        if rest.pop("double", None) is True or rest.pop("double_click", None) is True:
            rest.setdefault("count", 2)
    if verb in ("click", "drag"):
        for name in ("modifiers", "modifier", "holding", "hold_keys"):
            if rest.get(name) and "hold" not in rest:
                rest["hold"] = "+".join(map(str, held)) if isinstance(held := rest.pop(name), (list, tuple)) else held
    if said.startswith("double"):
        rest.setdefault("count", 2)
    elif said.startswith("triple"):
        rest.setdefault("count", 3)
    elif said.startswith("right"):
        rest.setdefault("button", "right")
    elif said.startswith("middle"):
        rest.setdefault("button", "middle")
    for name in ("element", "control", "element_id", "index"):
        if name in rest and "id" not in rest and verb not in ("switch", "close"):
            rest["id"] = rest.pop(name)
    for name in IDS:
        if isinstance(rest.get(name), list) and len(rest[name]) == 1:
            rest[name] = rest[name][0]
    if verb == "drag":
        if "start_coordinate" in rest and "coordinate" in rest:
            rest["to"] = rest.pop("coordinate")
        _both_ends(rest)
    if verb != "draw":
        for name in POINTS:
            if name in rest and "x" not in rest and isinstance(rest[name], (list, tuple)) and len(rest[name]) == 2:
                rest["x"], rest["y"] = rest.pop(name)
    if isinstance(rest.get("x"), (list, tuple)) and len(rest["x"]) == 2 and "y" not in rest:
        rest["x"], rest["y"] = rest["x"]
    for name in (*NUMBERS, *IDS):
        if name in rest:
            rest[name] = _number(rest[name])
    if verb == "key" and isinstance(rest.get("keys"), (list, tuple)) and all(isinstance(k, str) for k in rest["keys"]):
        rest["keys"] = "+".join(rest["keys"])
    if verb == "scroll" and isinstance(way := rest.pop("direction", None), str):
        amount = rest.get("amount", 5)
        if isinstance(amount, (int, float)):
            rest["amount"] = -abs(amount) if way.lower() in ("up", "left") else abs(amount)
        if way.lower() in ("left", "right"):
            rest["sideways"] = True
    if verb in SAYS and type(told := rest.get("text")) in (int, float, list):  # an answer such as 42, or lines in a list
        rest["text"] = "\n".join(map(str, told)) if isinstance(told, list) else str(told)
    if verb == "type" and type(rest.get("text")) in (int, float):
        rest["text"] = str(rest["text"])
    if verb == "done" and not isinstance(rest.get("text"), str):
        rest["text"] = ""
    return _fractions({"do": verb, **rest})


def _both_ends(rest: dict) -> None:
    """Where a drag starts and where it ends, in the many ways that people and tools write it."""
    ends = (("x", "y", ("from", "start", "start_coordinate", "source", "begin"), (("from_x", "from_y"), ("x1", "y1"), ("start_x", "start_y"))),
            ("to_x", "to_y", ("to", "end", "end_coordinate", "target", "destination"), (("x2", "y2"), ("end_x", "end_y"), ("tox", "toy"))))
    for x, y, whole, apart in ends:
        if x in rest or "points" in rest:
            continue
        for name in whole:
            spot = rest.get(name)
            if isinstance(spot, dict) and {"x", "y"} <= set(spot):
                spot = [spot["x"], spot["y"]]
            if isinstance(spot, (list, tuple)) and len(spot) == 2:
                rest.pop(name)
                rest[x], rest[y] = spot
                break
        for a, b in apart:
            if x not in rest and a in rest and b in rest:
                rest[x], rest[y] = rest.pop(a), rest.pop(b)


def _verb(obj: dict) -> tuple[str | None, dict]:
    for key in VERB_KEYS:
        word = obj.get(key)
        if isinstance(word, dict) and key == "action":
            return _verb(word)
        if not isinstance(word, str):
            continue
        name = word.strip().lower().replace("-", "_").replace(" ", "_")
        if key != "do" and name not in OURS and name not in ALIASES:
            continue
        rest = {k: v for k, v in obj.items() if k != key}
        for inside in INSIDE:
            if isinstance(rest.get(inside), str) and rest[inside].lstrip().startswith("{"):
                rest[inside] = load(rest[inside])
            if isinstance(rest.get(inside), dict):
                rest |= rest.pop(inside)
        return (name if name in OURS or name in ALIASES else word), rest
    if len(obj) == 1:  # {"click": 12} or {"type": "hello"}
        (name, value), = obj.items()
        name = str(name).lower()
        verb = ALIASES.get(name, name)
        if verb not in OURS:
            return None, {}
        if isinstance(value, dict):
            return name, dict(value)
        if isinstance(value, (list, tuple)) and len(value) == 2 and verb in ("click", "move"):
            return name, {"x": value[0], "y": value[1]}
        field = {"click": "id", "move": "id", "type": "text", "key": "keys", "open": "target", "switch": "window", "close": "window", "scroll": "amount",
                 "wait": "seconds", "watch": "seconds", "find": "text", "done": "text", "ask": "text", "note": "text"}.get(verb)
        if field:
            return name, {field: value}
        if verb == "look":
            return name, {}
    return None, {}


def _fractions(action: dict) -> dict:
    """0.45, 0.3 is a place given in parts of one. In thousandths it would be the very corner, which nobody means."""
    for a, b in (("x", "y"), ("to_x", "to_y")):
        x, y = action.get(a), action.get(b)
        if type(x) in (int, float) and type(y) in (int, float) and 0 <= x <= 1 and 0 <= y <= 1 \
                and (0 < x < 1 or 0 < y < 1):
            action[a], action[b] = round(x * 1000, 1), round(y * 1000, 1)
    return action


def meant_as_one(obj: object, raw: str) -> bool:
    """True if unreadable text was meant to be an action, so that nothing after it may run as if it had worked."""
    if isinstance(obj, dict):
        return bool(FIELDS & {str(k) for k in obj}) or "do" in obj
    return bool(re.match(r"\s*\{\s*[\"'“]?(?:do|action|" + "|".join(OURS) + r")\b", raw))


PYTHON = re.compile(r"\s*(?:pyautogui|time)\.(\w+)\((.*)\)\s*;?\s*(?:#.*)?", re.S)
BUTTONS = {"click": {}, "doubleClick": {"count": 2}, "tripleClick": {"count": 3}, "rightClick": {"button": "right"},
           "middleClick": {"button": "middle"}, "moveTo": {}}


def python_call(line: str) -> dict | None:
    """One line of the small Python programs Kimi is used to steering a computer with, such as
    pyautogui.click(x=0.52, y=0.31). Its places are parts of one; real pixels can't be told from
    thousandths, so those are refused."""
    if not (m := PYTHON.fullmatch(line)):
        return None
    try:
        call = ast.parse(f"f({m[2]})", mode="eval").body
        given = [ast.literal_eval(a) for a in call.args]
        named = {k.arg: ast.literal_eval(k.value) for k in call.keywords}
    except (ValueError, TypeError, SyntaxError, AttributeError):
        return None
    name = m[1]
    if name == "sleep" and given:
        return {"do": "wait", "seconds": given[0]}
    if name in BUTTONS:
        places = given[0] if len(given) == 1 and isinstance(given[0], (list, tuple)) else given[:2]
        x, y = (*places, None, None)[:2]
        x, y = named.get("x", x), named.get("y", y)
        if not all(type(v) in (int, float) and 0 <= v <= 1 for v in (x, y)):
            return None
        out = {"do": "move" if name == "moveTo" else "click", "x": round(x * 1000, 1), "y": round(y * 1000, 1), **BUTTONS[name]}
        if named.get("button") in ("right", "middle"):
            out["button"] = named["button"]
        if named.get("clicks") in (2, 3):
            out["count"] = named["clicks"]
        return out
    words = given or list(named.values())
    if name in ("write", "typewrite") and words and isinstance(words[0], str):
        return {"do": "type", "text": words[0]}
    if name == "press" and words and isinstance(words[0], str):
        times = named.get("presses", given[1] if len(given) > 1 else 1)
        return {"do": "key", "keys": words[0], **({"repeat": times} if type(times) is int and times > 1 else {})}
    if name == "hotkey" and given and all(isinstance(k, str) for k in given):
        return {"do": "key", "keys": "+".join(given)}
    if name in ("scroll", "vscroll") and words and type(words[0]) in (int, float) and words[0]:
        # There, up is positive. Its steps range from single clicks to hundreds.
        size = abs(words[0]) if abs(words[0]) <= 15 else abs(words[0]) / 100
        return {"do": "scroll", "amount": max(1, min(15, round(size))) * (-1 if words[0] > 0 else 1)}
    return None
