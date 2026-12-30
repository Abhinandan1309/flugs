"""Every automated test, side by side in at most three lanes:

    .venv\\Scripts\\python tests/run_all.py            one line per lane, and every failure
    .venv\\Scripts\\python tests/run_all.py --lanes 2  for a PC with little memory

New files named test_*.py are picked up by themselves. How long each took is remembered in the temporary folder, so that the
lanes end at about the same time.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMES = Path(tempfile.gettempdir()) / "flugs-test-times.json"
LIMIT = 1200  # seconds for a lane, after which something hangs


def share(files: list[str], times: dict[str, float], lanes: int) -> list[list[str]]:
    """The slowest first, each to the lane that has the least to do. A new file counts as an average one."""
    usual = sum(times.values()) / len(times) if times else 1.0
    out = [[0.0, []] for _ in range(max(1, min(lanes, len(files))))]
    for f in sorted(files, key=lambda f: -times.get(f, usual)):
        lane = min(out, key=lambda x: x[0])
        lane[0] += times.get(f, usual)
        lane[1].append(f)
    return [sorted(names) for _, names in out]


def known() -> dict[str, float]:
    try:
        return {str(k): float(v) for k, v in json.loads(TIMES.read_text("utf-8")).items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def crashed(text: str) -> str:
    """What is known of a crash: its kind and the thread it was in, which stand first, and the end."""
    at = max(text.rfind("Fatal Python error"), text.rfind("Windows fatal exception"))
    if at < 0:
        return text[-6000:]
    here = text.find("Current thread", at)
    return text[max(0, at - 300):at + 1500] + ("\n...\n" + text[here:here + 3000] if here > at + 1500 else "") + "\n...\n" + text[-3000:]


def main() -> int:
    ask = argparse.ArgumentParser(description="Runs every automated test")
    ask.add_argument("--lanes", type=int, default=3, choices=(1, 2, 3))
    lanes, begun, times = ask.parse_args().lanes, time.monotonic(), known()
    files = sorted(p.name for p in (ROOT / "tests").glob("test_*.py"))
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1"}
    running, bad = [], False
    with tempfile.TemporaryDirectory() as folder:
        for n, names in enumerate(share(files, times, lanes), 1):
            log = open(Path(folder) / f"lane{n}.txt", "w+", encoding="utf-8")
            command = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-o", "faulthandler_timeout=120", "-q", "--tb=short", "-rfE", "--durations=0", "--durations-min=0.01", *(f"tests/{f}" for f in names)]
            running.append((n, names, log, subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)))
        for n, names, log, process in running:
            try:
                code = process.wait(max(1.0, LIMIT - (time.monotonic() - begun)))
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                code = -1
            log.seek(0)
            text = log.read()
            log.close()
            ended = re.findall(r"^(?:=+ )?(\d+ (?:passed|failed|error).*? in .*?)(?: =+)?$", text, re.M)
            print(f"Lane {n}: {len(names)} files, {ended[-1] if ended else 'did not finish'}", flush=True)
            if code:
                bad = True
                cut = min((i for i in (text.find("= FAILURES"), text.find("= ERRORS")) if i >= 0), default=-1)
                print(re.sub(r"\n=+ slowest durations.*?(?==+ short test summary)", "\n", text[cut:], flags=re.S) if cut >= 0 else crashed(text), flush=True)
                if not ended:
                    print("Its files, in this order:", " ".join(names), flush=True)
            took: dict[str, float] = {}
            for seconds, name in re.findall(r"^([\d.]+)s (?:call|setup|teardown)\s+tests[/\\](test_\w+\.py)", text, re.M):
                took[name] = took.get(name, 0.0) + float(seconds)
            if ended:
                times.update({f: round(took.get(f, 0.0) + 0.5, 1) for f in names})
    try:
        TIMES.write_text(json.dumps({f: t for f, t in times.items() if f in files}), "utf-8")
    except OSError:
        pass
    print(f"{'Something failed' if bad else 'All passed'}, {time.monotonic() - begun:.0f} s")
    return int(bad)


if __name__ == "__main__":
    sys.exit(main())
