"""Checks the model server and picks its quickest working settings. Run it with check.bat.

It sends only made-up text and drawings, never your screen.
"""
from __future__ import annotations

import base64
import io
import os
import statistics as st
import sys
import time

from PIL import Image, ImageDraw

from . import aim, form, hadley, kits, missed, models, win32
from .brain import ActionParser, Brain, BrainError, system_prompt
from .config import Settings, adopt_key, get_key

SPOTS = [(150, 120), (820, 180), (480, 330), (240, 560), (760, 640), (520, 860)]  # out of 1000
WIDTH, HEIGHT = models.picture_size(1920, 1080, 1680)  # what the app sends from an ordinary screen


def target(x: int, y: int) -> str:
    """A plain window with one red button, as a picture."""
    image = Image.new("RGB", (WIDTH, HEIGHT), "#eef0f2")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 34), fill="#2b579a")
    for row in range(90, HEIGHT, 60):
        draw.line((60, row, WIDTH - 60, row), fill="#d5d9dd", width=2)
    px, py = x * WIDTH // 1000, y * HEIGHT // 1000
    draw.rectangle((px - 34, py - 15, px + 34, py + 15), fill="#d02020")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def question(s: Settings, screen: str, image: str | None = None, task: str = "") -> list[dict]:
    """What the app sends for a small job: the core of the instructions, the screen, and the request last."""
    task = task or ("click the red button" if image else "press Save")
    last = {"type": "text", "text": f"New from the user:\nUSER: {task}"}
    if image:
        if s.pixel_points:
            w, h = Image.open(io.BytesIO(base64.b64decode(image.split(",")[1]))).size
            screen = screen.replace("Controls in", f"The picture is {w} x {h} pixels.\nControls in", 1)
        content = [{"type": "text", "text": screen}, {"type": "image_url", "image_url": {"url": image}}]
    rules = system_prompt(s.send_images, s.instructions, s.memory, s.short_actions, ask_first=s.ask_first, pixels=s.pixel_points)
    return [{"role": "system", "content": kits.split(rules)[0]},
            {"role": "user", "content": "So far:\n"},
            {"role": "user", "content": content + [last] if image else f"{screen}\n{last['text']}"}]


SCREEN = "Front window: Test (test.exe)\nControls in the front window (id kind name @x,y):\n" \
         + "\n".join(f"{i} button 'Item {i}' @{i * 9},{i * 7}" for i in range(1, 90)) + "\n90 button 'Save' @500,500"
EMPTY = "Front window: Test (test.exe)\nControls in the front window (id kind name @x,y):\n(none reported; use the picture and x, y)"


class Halted(RuntimeError):
    """The person wants the model for something else."""


def ask(brain: Brain, messages: list[dict], careful: bool = False) -> dict:
    """Times one reply: the first sign of life, the first whole action, and whether it was thinking."""
    if brain.halt():
        raise Halted
    parser, started = ActionParser(), time.perf_counter()
    out = {"first": None, "action": None, "did": None, "thought": False}
    for kind, text in brain.pieces(messages, careful):
        now = time.perf_counter() - started
        out["first"] = out["first"] or now
        if kind == "thinking" or "<think>" in text:
            out["thought"] = True
        if kind == "text":
            for action in parser.feed(text):
                out["action"], out["did"] = now, action
                return out
    for action in parser.finish():
        out["action"], out["did"] = time.perf_counter() - started, action
        break
    return out


def pick_quickest(brain: Brain, s: Settings, say) -> bool:
    """Finds the way of switching thinking off that this server obeys."""
    results = []
    s.extra_body = models.fit(s.extra_body, s.model)
    for extra in [s.extra_body, *[e for e in models.quick_options(s.model) if e != s.extra_body]]:
        s.extra_body = extra
        try:
            ask(brain, question(s, SCREEN))  # the first one isn't cached yet
            r = ask(brain, question(s, SCREEN))
        except BrainError as exc:
            say(f"  {extra or 'no extra options'}: refused ({str(exc)[:90]})")
            continue
        works = r["did"] == {"do": "click", "id": 90}
        say(f"  {extra or 'no extra options'}: {'answered' if works else 'wrong or no answer'}"
            + (f" in {r['action']:.2f} s" if r["action"] else "") + (", but it was thinking" if r["thought"] else ""))
        if works:
            results.append((r["thought"], r["action"], extra))
            if not r["thought"]:
                break
    if not results:
        return False
    s.extra_body = min(results, key=lambda r: r[:2])[2]
    return True


def try_thinking(brain: Brain, s: Settings, say) -> None:
    """Checks the moment of thought that is allowed when a task gets stuck."""
    if not models.careful(s.extra_body):
        say("  This server has no known way to think for a moment, so that stays off.")
        s.think_when_stuck = False
        return
    try:
        r = ask(brain, question(s, SCREEN), careful=True)
    except BrainError as exc:
        say(f"  Thinking for a moment was refused, so that stays off ({str(exc)[:90]})")
        s.think_when_stuck = False
        return
    if brain.no_thought:
        say("  Thinking for a moment was refused, so that stays off")
        s.think_when_stuck = False
        return
    s.think_when_stuck = r["did"] == {"do": "click", "id": 90}
    say(f"  When stuck it may think first: " + (f"answers in {r['action']:.1f} s" + ("" if r["thought"] else ", but no thoughts were seen")
                                                if s.think_when_stuck else
                                                "it gave no usable answer that way, so that stays off"))


WORTH_IT = 0.15  # seconds a step. For less, the form that leaves no doubt is better: a short drag was once lost without a word


def try_short_actions(brain: Brain, s: Settings, say) -> None:
    """Uses "click 12" instead of JSON, if the model gets it right every time and it is no slower."""
    def tried(short: bool) -> tuple[bool, float]:
        s.short_actions = short
        ask(brain, question(s, SCREEN))  # the first one isn't cached yet
        got = [ask(brain, question(s, SCREEN, task=f"press Item {i}")) for i in (7, 31, 58, 74)]
        return all(r["did"] == {"do": "click", "id": i} for r, i in zip(got, (7, 31, 58, 74))), \
            st.median(r["action"] or 99 for r in got)

    (json_ok, json_time), (short_ok, short_time) = tried(False), tried(True)
    s.short_actions = short_ok and (not json_ok or json_time - short_time > WORTH_IT)
    say(f"  JSON commands {json_time:.2f} s{'' if json_ok else ' (with mistakes)'}, short commands {short_time:.2f} s"
        f"{'' if short_ok else ' (with mistakes)'}. Using {'short' if s.short_actions else 'JSON'}.")


def measure_reading_ahead(brain: Brain, s: Settings, say) -> None:
    """How much sooner it answers when it has seen the picture before the request arrives."""
    times = {False: [], True: []}
    for n, (x, y) in enumerate(SPOTS):
        messages = question(s, EMPTY, target(x + 13, y + 9))  # pictures it hasn't seen yet
        if ahead := bool(n % 2):
            brain.warm_up([*messages[:-1], {"role": "user", "content": messages[-1]["content"][:-1]}])
        times[ahead].append(ask(brain, messages)["action"] or 99)
    say(f"  First action {st.median(times[False]):.2f} s after the request, or {st.median(times[True]):.2f} s "
        "when it saw the screen while you were talking")


def measure_rules(brain: Brain, s: Settings, say) -> None:
    """What the length of the instructions costs: when the server reads them for the first time, and in an ordinary step,
    when it remembers them and only the screen is new. And what it costs to let the model think first."""
    times: dict[tuple[bool, str], list[float]] = {}
    for n in range(6):
        half = bool(n % 2)
        rules = question(s, SCREEN)[0]["content"]
        rules = f"Check {time.time_ns()}.\n{rules[:rules.rfind(chr(10), 0, len(rules) // 2)] if half else rules}"  # so that it can't know them yet
        for how in ("new", "step", "thought")[:2 if half else 3]:
            messages = question(s, SCREEN.replace("Test (", f"Test {time.time_ns()} (", 1))
            messages[0] = {"role": "system", "content": rules}
            reply = ask(brain, messages, careful=how == "thought")
            times.setdefault((half, how), []).append((reply["action"] if how == "thought" else reply["first"]) or 99)
    new, step, less, less_step, thought = (st.median(times[k]) for k in ((False, "new"), (False, "step"), (True, "new"), (True, "step"), (False, "thought")))
    say(f"  Instructions of {len(question(s, SCREEN)[0]['content']):,} letters: first word after {new:.2f} s when they are new to the server, "
        f"{step:.2f} s in an ordinary step. Half as long: {less:.2f} s and {less_step:.2f} s. First action when it thinks first: {thought:.2f} s")


def clicked(s: Settings, r: dict, size: tuple[int, int]) -> tuple[float, float] | None:
    """Where on the picture it clicked, in thousandths."""
    did = r["did"] or {}
    if did.get("do") != "click" or not all(isinstance(did.get(k), (int, float)) for k in "xy"):
        return None
    if s.pixel_points:
        did = models.from_pixels(did, size)
    return did["x"], did["y"]


def measure_offset(brain: Brain, s: Settings, say) -> list[float] | None:
    """Finds out how the model gives places. Asked for thousandths, some answer in pixels anyway, as they were trained to."""
    s.pixel_points = False
    shift, spread = _aim(brain, s, say)
    if shift is None or spread <= UNEVEN:
        return shift
    s.pixel_points = True
    other, better = _aim(brain, s, say)
    s.pixel_points = other is not None and better <= UNEVEN and better < spread
    if s.pixel_points:
        say("  This model aims better in pixels, so it will be asked for those.")
        return other
    return shift


UNEVEN = 12  # thousandths


def _aim(brain: Brain, s: Settings, say) -> tuple[list[float] | None, float]:
    """Clicks on drawn buttons. Some servers aim a constant distance too high or low, which can be corrected."""
    errors, times = [], []
    for x, y in SPOTS:
        r = ask(brain, question(s, EMPTY, target(x, y)))
        if at := clicked(s, r, (WIDTH, HEIGHT)):
            errors.append((at[0] - x, at[1] - y))
            times.append(r["action"])
    if len(errors) < 4:
        say("  The model didn't click on the picture. Check that image input is switched on in the server.")
        return None, 999.0
    shift = [st.median(e[i] for e in errors) for i in (0, 1)]
    spread = [st.median(abs(e[i] - shift[i]) for e in errors) for i in (0, 1)]
    say(f"  Aim: {shift[0]:+.0f} across, {shift[1]:+.0f} down (out of 1000), varying by {max(spread):.0f}. "
        f"Reply with a picture: {st.median(times):.2f} s")
    if max(spread) > UNEVEN:
        return [0.0, 0.0], max(spread)
    return [-v if abs(v) >= 6 else 0.0 for v in shift], max(spread)


def measure_screens(brain: Brain, s: Settings, sizes: list[tuple[int, int]], say) -> None:
    """How it aims on pictures of exactly the size of each screen in use. That differs from size to size."""
    s.aims, s.window_only = {}, False
    for size in dict.fromkeys(sizes):
        found = aim.measure(lambda url, sent: clicked(s, ask(brain, question(s, EMPTY, url)), sent), size, s.frame_width)
        if found is None:
            say(f"  Screen {size[0]} x {size[1]}: it didn't click on the pictures often enough to measure its aim.")
            continue
        s.aims[aim.key(size)] = found
        say(f"  Screen {size[0]} x {size[1]}: " + aim.told(found))


def try_showing_misses(brain: Brain, s: Settings, say, shift: list[float]) -> None:
    """After a click that did nothing: does it hit more often when it is shown where that click landed?

    `shift` puts its usual error right, as in real use. Without it, a model that always aims a little too high never hits here."""
    def again(url: str, x: float, y: float, crossed: bool) -> tuple[float, float] | None:
        x, y = x - shift[0], y - shift[1]  # the place it gave itself; the click landed where that was corrected to
        told = {"x": x * WIDTH / 1000, "y": y * HEIGHT / 1000} if s.pixel_points else {"x": x, "y": y}
        messages = question(s, EMPTY, url, "click the red dot")
        messages[1]["content"] += (f"USER: click the red dot\nOK click x={told['x']:.0f} y={told['y']:.0f}: clicked\n"
                                   f"AFTER THAT: nothing on the screen has changed so far, 0.8 s after it{missed.SAID if crossed else ''}")
        at = clicked(s, ask(brain, messages), (WIDTH, HEIGHT))
        return at and (at[0] + shift[0], at[1] + shift[1])
    s.show_miss, without, with_ = missed.helps(again, (WIDTH, HEIGHT))
    say(f"  After a miss it hits {without} of {len(missed.DOTS)} small dots, and {with_} when it is shown where it clicked: {'on' if s.show_miss else 'off'}")


def screens() -> list[tuple[int, int]]:
    return [(m.box[2] - m.box[0], m.box[3] - m.box[1]) for m in win32.monitors()]


def try_strict_form(brain: Brain, s: Settings, say) -> None:
    """Lets the server itself keep replies to the form of actions, if it really does and is no slower for it."""
    def tried() -> tuple[bool, float]:
        ask(brain, question(s, SCREEN))  # the first one isn't cached yet
        got = [ask(brain, question(s, SCREEN, task=f"press Item {i}")) for i in (7, 31, 58, 74)]
        return all(r["did"] == {"do": "click", "id": i} for r, i in zip(got, (7, 31, 58, 74))), st.median(r["action"] or 99 for r in got)

    s.strict_form = "no"
    if s.short_actions:
        return
    (_, usual), found = tried(), ""
    for way in form.FIELD:
        if brain.halt():
            s.strict_form = ""
            raise Halted
        s.strict_form, brain.probing = way, form.PROBE
        try:
            said = "".join(text for kind, text in brain.pieces([{"role": "user", "content": "Say hello."}]) if kind == "text")
        except BrainError:
            said = ""
        finally:
            brain.probing = ""
        if form.PROOF.fullmatch(said):
            found = way
            break
    s.strict_form = found or "no"
    if not found:
        say("  This server can't keep replies to a set form, so they're only checked here.")
        return
    try:
        right, took = tried()
    except BrainError:
        right, took = False, 0.0
    if not right or brain.free_form or took - usual > WORTH_IT:
        s.strict_form = "no"
    say(f"  Replies kept to the right form by the server: " + (f"on ({took:.2f} s, {usual:.2f} s without)" if s.strict_form == found else
                                                              f"off, as it {'was slower' if right else 'gave wrong answers'}"))


def run_form(s: Settings, key: str, say=print, halt=lambda: False) -> bool:
    """Only this one question, for a server that was checked by an earlier version."""
    brain = Brain(s, key)
    brain.halt = halt
    try:
        try_strict_form(brain, s, say)
        return True
    except BrainError as exc:
        s.strict_form = ""
        say(f"  {exc}")
        return False
    finally:
        brain.close()


def run(s: Settings, key: str, say=print, halt=lambda: False, sizes: list[tuple[int, int]] | None = None) -> bool:
    brain = Brain(s, key)
    brain.halt = halt
    try:
        say(f"Server: {s.server_url}")
        names = brain.models()
        say(f"  Models: {', '.join(names)}")
        if s.model not in names and len(names) == 1:
            s.model = names[0]
        say(f"This PC: {os.cpu_count()} processors, {hadley.free_mb() / 1000:.1f} GB of memory free")
        say("Finding the quickest way to answer")
        if not pick_quickest(brain, s, say):
            say("  The model didn't give a usable answer with any setting.")
            return False
        times = [r for r in (ask(brain, question(s, SCREEN)) for _ in range(6)) if r["action"]]
        if not times:
            say("  The answers stopped part-way through. Try again when the server is less busy.")
            return False
        first, action = (st.median(r[k] for r in times) for k in ("first", "action"))
        say(f"  Typical: first word {first:.2f} s, first action {action:.2f} s")
        measure_rules(brain, s, say)
        s.strict_form = ""
        try_short_actions(brain, s, say)
        try_strict_form(brain, s, say)
        try_thinking(brain, s, say)
        s.click_shift = [0.0, 0.0]
        if s.send_images:
            say("Checking that it can see and aim")
            if (shift := measure_offset(brain, s, say)) is None:
                return False
            measure_screens(brain, s, sizes or screens(), say)
            measure_reading_ahead(brain, s, say)
            try_showing_misses(brain, s, say, shift)
        return True
    except BrainError as exc:
        say(f"  {exc}")
        return False
    finally:
        brain.close()


def main() -> int:
    win32.enable_dpi_awareness()
    s = Settings.load()
    if not s.server_url:
        print("Add the server address in Flugs's Settings first.")
        return 1
    adopt_key(s.server_url)
    ok = run(s, get_key(s.server_url))
    if ok:
        s.note_server(tuned=True)
        s.save()
        print("Saved. Start Flugs again to use these settings.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
