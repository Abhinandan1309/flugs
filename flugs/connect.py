"""Works out the rest from whatever address the person has: the exact path, the model and how to ask it."""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit

import httpx

from . import models
from .config import is_private_host

ENDS = re.compile(r"/(?:chat/completions|completions|models|docs|health|chat|api/models)$", re.I)
PORTS = (8000, 30000, 8080, 11434, 1234)  # where vLLM, SGLang, Ollama, LM Studio and others usually listen
GOOD = re.compile(r"deepseek|kimi", re.I)
NOT_CHAT = re.compile(r"embed|rerank|bge|whisper|tts|speech", re.I)
ONLINE = True  # whether setup offers the services below. Not where the model runs in the same building and no picture may leave it


@dataclass(frozen=True)
class Service:
    """A model on the internet that anyone can use with an API key."""
    name: str
    url: str
    model: str
    keys: str  # the page where people get a key
    quick: Callable[[str], dict]  # how it's told not to think, or as little as it can


SERVICES = (
    Service("DeepSeek", "https://api.deepseek.com/v1", "deepseek-flash", "https://platform.deepseek.com/api_keys", lambda model: models.DEEPSEEK_API_OFF),
    Service("OpenRouter", "https://openrouter.ai/api/v1", "deepseek/deepseek-v4.1-flash-1214", "https://openrouter.ai/keys",
            lambda model: models.ROUTER_LOW if models.KIMI.search(model.lower()) else models.ROUTER_OFF),
)


def service(url: str) -> Service | None:
    """The service at this address, if it's one of those above."""
    try:
        host = urlsplit(url or "").netloc.lower()
    except ValueError:
        return None
    return next((s for s in SERVICES if urlsplit(s.url).netloc == host), None)


class NotFound(RuntimeError):
    pass


def near(host: str) -> bool:
    """Whether a name or number can only be this PC or something on its own network."""
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return "." not in host


def candidates(typed: str) -> list[str]:
    """The addresses that something like “10.0.0.5:8000” or “http://host/v1/chat/completions” may stand for."""
    text = typed.strip().strip("\"'").rstrip("/")
    if not text or re.search(r"\s", text):
        return []
    if "://" not in text:
        try:
            host = urlsplit("http://" + text).hostname or ""
        except ValueError:
            return []
        if not near(host):  # out on the internet, so with encryption if it has that
            return candidates("https://" + text) + candidates("http://" + text)
        text = "http://" + text
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return []
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return []
    path = parts.path.rstrip("/")
    while (shorter := ENDS.sub("", path)) != path:
        path = shorter
    base = urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    if re.search(r"/(?:v\d+|api)$", path):
        out = [base]
    else:
        out = [base + "/v1", base + "/api"]  # the second is how Open WebUI passes requests on
    if port is None and parts.scheme == "http" and not path:
        host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
        out += [f"http://{host}:{p}/v1" for p in PORTS]
    return out


def sees(model: dict) -> bool:
    """Whether a model takes pictures, as far as its server says."""
    about = model.get("architecture")
    takes = model.get("input_modalities") or (about.get("input_modalities") if isinstance(about, dict) else None)
    return not isinstance(takes, list) or "image" in takes


def find(typed: str, key: str = "", timeout: float = 4.0) -> tuple[str, list[str]]:
    """The address that answers as a model server, and its models. Says in plain words what is wrong otherwise."""
    tries = candidates(typed)
    if not tries:
        raise NotFound("That doesn't look like a server address. It should be something like 10.0.0.5:8000.")
    page = refused = answered = unsent = False
    http = httpx.Client(trust_env=bool(service(tries[0])), timeout=httpx.Timeout(timeout, connect=min(timeout, 3)))  # not closed here: slower ones may still use it

    def ask(base: str, key: str = "") -> httpx.Response | None:
        try:
            return http.get(base + "/models", headers={"Authorization": f"Bearer {key}"} if key else {})
        except (httpx.HTTPError, httpx.InvalidURL):
            return None
    pool = ThreadPoolExecutor(len(tries), thread_name_prefix="connect")
    asked = [pool.submit(ask, base) for base in tries]  # all at once: a wrong address should be told in seconds
    pool.shutdown(wait=False)
    for base, answer in zip(tries, asked):
        if (r := answer.result()) is None:
            continue
        if key and (r.status_code in (401, 403) or r.status_code == 200 and "json" in r.headers.get("content-type", "")):
            # The key goes only to what looks like a model server, and never readable across the internet, unless they typed http:// themselves.
            if not (base.startswith("https://") or "://" in typed or is_private_host(base)):
                unsent = True
                continue
            r = ask(base, key) or r
        answered = True
        refused = refused or r.status_code in (401, 403)
        page = page or "text/html" in r.headers.get("content-type", "")
        try:
            listed = [m for m in r.json()["data"] if isinstance(m["id"], str)] if r.status_code == 200 else []
            names = [m["id"] for m in [m for m in listed if sees(m)] or listed]
        except (ValueError, KeyError, TypeError):
            continue
        if names:
            return base, names
    if refused:
        raise NotFound("The server wants an access key, or doesn't accept this one.")
    if unsent:
        raise NotFound("That server answers only without encryption, so your key wasn't sent. If you trust the network, type the whole address, starting with http://.")
    if page:
        raise NotFound("That is a web page, such as a chat site, not the model server itself. Ask whoever runs the server for the API address.")
    if answered:
        raise NotFound("Something answers there, but it isn't a model server, or no model is loaded.")
    raise NotFound("Nothing answers at that address. Check it, and that the model is running.")


def try_key(url: str, key: str, model: str, timeout: float = 30.0) -> None:
    """Asks a service on the internet for one word. Some list their models to anyone, so only this shows that the key works, that there is credit, and that the model is there."""
    body = {"model": model, "messages": [{"role": "user", "content": "Say OK."}], "max_tokens": 16, **options_for({}, model, url)}
    try:
        r = httpx.post(url + "/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"} if key else {}, timeout=httpx.Timeout(timeout, connect=5))
    except httpx.HTTPError as exc:
        raise NotFound("The service doesn't answer. Check that this PC is on the internet, then try again.") from exc
    wrong = {401: "The service doesn't accept this key. Copy it again, all of it.", 402: "The key works, but the account has no credit left. Add some on the service's website, then try again.",
             403: "The service refuses this key. Check on its website what the key may be used for.", 404: f"The service has no model called {model}."}
    if r.status_code in wrong:
        raise NotFound(wrong[r.status_code])  # anything else, such as being busy, will pass or is told when it matters


def choose(names: list[str], wanted: str) -> str:
    """The model to use: the one named if it's there, or else the likeliest."""
    if wanted in names:
        return wanted
    chat = [n for n in names if not NOT_CHAT.search(n)] or names
    tail = wanted.split("/")[-1].lower()
    return next((n for n in chat if tail and n.split("/")[-1].lower() == tail),
                next((n for n in chat if GOOD.search(n)), chat[0]))


def short_name(model: str) -> str:
    return model.rstrip("/").split("/")[-1]


def named(text: str, servers: list[dict]) -> dict | None:
    """The known server that “use Kimi” or “switch to DeepSeek” means."""
    m = re.fullmatch(r"(?:please )?(?:use|switch to|change to|go back to) (?:the )?([\w.\- ]{2,40}?)(?: model)?(?: instead| now| again| please)*[.!]?", text.strip(), re.I)
    if not m:
        return None
    word = re.sub(r"[^a-z0-9]", "", m[1].lower())
    fits = [s for s in servers if len(word) >= 4 and re.sub(r"[^a-z0-9]", "", short_name(s["model"]).lower()).startswith(word)]
    return fits[0] if len(fits) == 1 else None


def options_for(extra: dict, model: str, url: str = "") -> dict:
    """The usual options for this model, unless the person set others that it takes."""
    if known := service(url):
        return known.quick(model)
    return models.fit(extra, model) or models.quick_options(model)[0]
