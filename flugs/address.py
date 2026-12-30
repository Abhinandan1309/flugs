"""Addresses of computers and user names that were said aloud: written the way they are typed, checked for being whole,
and compared with the computers that Remote Desktop has saved on this PC."""
from __future__ import annotations

import re

SIGNS = {"underscore": "_", "under score": "_", "backslash": "\\", "back slash": "\\", "hyphen": "-", "dash": "-"}
SAID = re.compile(r"(?<=\w)\s+(under ?score|back ?slash|hyphen|dash)\s+(?=\w)", re.I)
NAME = re.compile(r"\b(user ?names?|user id|login|log ?in|user|e-?mail|mail|address|account|id)\b(\s+(?:is|as|with|name|to|[:=]))*\s+", re.I)
# “look at amazon.com” is no address and “priya at amazon.com” is one. Only a name nobody says otherwise is joined here; the rest is for the model to tell
MAIL = re.compile(r"\b([\w.+-]+)\s+at\s+((?:[\w-]+(?:\.| dot ))+(?:com|org|net|in|io|co|edu|gov|dev|uk|kr)\b(?:\.[a-z]{2}\b)?)", re.I)
PLAIN = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")  # a word like any other
DOTTED = re.compile(r"(?<![\w.])\d{1,4}(?:\.\d{1,4})+(?![\w]|\.\d)")
ABOUT = re.compile(r"\b(?:i\.?p\.?|connect\w*|remote\w*|rdp|ssh|ping|server|host|machine|computer|address)\b", re.I)
REMOTE = re.compile(r"\b(?:remote|rdp|mstsc)\b|\bconnect\b.{0,60}\b(?:machine|computer|pc|server|desktop|laptop|system)\b", re.I)


def written(text: str) -> str:
    """“corp backslash vikram” is corp\\vikram, “m.patel at contoso.com” is an address, “to172.16.0.9” has lost its space."""
    text = re.sub(r"\b([A-Za-z]{2,})(\d{1,3}(?:\.\d{1,3}){3})\b", r"\1 \2", text)

    def sign(m):
        word = re.sub(r"\s", "", m[1].lower())
        if not NAME.search(text[:m.start()]):
            return m[0]  # it may be the sign itself: “press the backslash key”
        return SIGNS[word]
    text = SAID.sub(sign, text)
    text = re.sub(r"\w+(?:[_\\]\w+)+", lambda m: m[0].lower() if "\\" in m[0] or m[0].count("_") else m[0], text)

    return MAIL.sub(lambda m: joined(m) if PLAIN.fullmatch(m[1]) is None else m[0], text)


def joined(m: re.Match) -> str:
    return f"{m[1]}@{re.sub(' dot ', '.', m[2], flags=re.I)}".lower()


def whole(value: str) -> bool:
    parts = value.split(".")
    return len(parts) == 4 and all(p.isdigit() and int(p) < 256 for p in parts)


def addresses(text: str) -> tuple[list[str], list[str]]:
    """The addresses in a request, and what was meant to be one but isn't."""
    good, odd = [], []
    for m in DOTTED.finditer(text):
        v = m[0]
        if whole(v):
            good.append(v)
        elif v.count(".") >= 2 and ABOUT.search(text) or v.count(".") == 1 and re.search(
                r"\b(?:ip|address|connect(?: \w+){0,3} to|remote(?: \w+){0,3} (?:to|into))\W+(?:address\W+)?(?:is\W+)?$", text[:m.start()], re.I):
            odd.append(v)
    return good, odd


def goes_on(text: str) -> bool:
    """Somebody is in the middle of saying an address or a user name, and takes a breath."""
    end = text.rstrip(" .,")
    if re.search(r"(?:\b(?:dot|point|underscore|backslash|username|user name|user id|ip|ip address)(?: is)?|[_\\@])$", end, re.I):
        return True
    m = re.search(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){0,2}$", end)
    if not m or re.search(r"\b(?:version|release|build|v)\W*$", end[:m.start()], re.I):
        return False
    return m[0].count(".") == 2 or bool(re.search(r"\b(?:connect|remote|rdp|ssh|ping|ip)\b(?:\W+[a-z']+){0,6}\W*$", end[:m.start()], re.I))



def saved() -> list[tuple[str, str]]:
    """The computers in the list of Remote Desktop, the newest first, each with the user name that was used."""
    try:
        import winreg
    except ImportError:
        return []
    out: dict[str, str] = {}
    base = r"Software\Microsoft\Terminal Server Client"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + r"\Default") as key:
            found = {n.upper(): v for n, v, _ in (winreg.EnumValue(key, i) for i in range(winreg.QueryInfoKey(key)[1])) if isinstance(v, str)}
        for i in range(10):
            if v := found.get(f"MRU{i}", "").strip():
                out.setdefault(v, "")
    except OSError:
        pass
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + r"\Servers") as key:
            for i in range(winreg.QueryInfoKey(key)[0]):
                name = winreg.EnumKey(key, i)
                with winreg.OpenKey(key, name) as one:
                    try:
                        out[name] = str(winreg.QueryValueEx(one, "UsernameHint")[0])
                    except OSError:
                        out.setdefault(name, "")
    except OSError:
        pass
    return list(out.items())[:12]


def near(a: str, b: str) -> bool:
    """One of the four numbers differs, and only a little, as when it was misheard."""
    x, y = a.split(":")[0].split("."), b.split(":")[0].split(".")
    if len(x) != 4 or len(y) != 4:
        return False
    apart = [(p, q) for p, q in zip(x, y) if p != q]
    if len(apart) != 1:
        return False
    p, q = apart[0]
    teens = lambda n: re.sub(r"1([3-9])$", r"\g<1>0", n)  # “eighteen” and “eighty”  # noqa: E731
    if teens(p) == teens(q):
        return True
    return sorted(p) == sorted(q) or p in q or q in p or len(p) == len(q) and sum(c != d for c, d in zip(p, q)) == 1


def advice(request: str, spoken: bool, known: list[tuple[str, str]] | None = None) -> list[str]:
    """What the model should know about the addresses in a request. Nothing, if there are none."""
    good, odd = addresses(request)
    lines = []
    if spoken:
        lines += [f"They said “{m[0]}”. If that is a mail address or a user name, it is typed {joined(m)}. If it is a place to look or go, leave it" for m in MAIL.finditer(request)][-3:]
        lines += [f"They said “{m[0]}”. If that is a name, it is typed {m[1]}{SIGNS[re.sub(r'\s', '', m[2].lower())]}{m[3]}. If they mean the sign itself, leave it"
                  for m in re.finditer(r"([\w.]+)\s+(under ?score|back ?slash)\s+([\w.]+)", request, re.I)][-3:]
    if odd and not good:
        lines.append(f"“{odd[-1]}” is not a whole IP address: it needs four numbers from 0 to 255. "
                     f"{'It was probably misheard or cut off. ' if spoken else ''}Don't type it. Say what you heard and ask for the address")
    if not REMOTE.search(request):
        return lines
    known = saved() if known is None else known
    tell = lambda host: host + (f" (user name {user})" if (user := dict(known).get(host)) else "")  # noqa: E731
    if known:
        lines.append(f"Computers saved in Remote Desktop: {', '.join(tell(h) for h, _ in known)}")
    hosts = {h.split(":")[0].lower(): h for h, _ in known}
    for v in good[-1:]:
        if v in hosts:
            lines.append(f"{v} is saved. Choose it from the list of the Computer box rather than typing it")
        elif spoken and (like := [h for h in hosts.values() if near(v, h)]):
            lines.append(f"{v} is not saved, but {' and '.join(like[:2])} {'is' if len(like) == 1 else 'are'}, and sounds much the same. "
                         f"Before typing either, ask which one is meant, with both as choices")
    return lines
