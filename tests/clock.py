"""A clock for one module. `time` itself is shared by all threads, so replacing its functions upsets whatever still runs from other tests."""
from types import SimpleNamespace


def own_clock(monkeypatch, module, **functions) -> None:
    monkeypatch.setattr(module, "time", SimpleNamespace(**vars(module.time) | functions))
