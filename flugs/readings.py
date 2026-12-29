"""What else a short request may have been. One spoken word gives the speech model little to go on, and what an accent does to it
can sound more like something else: “erase”, said in Indian English, is written down as “It is”. The right word is nearly always
close behind, so for a short phrase the model is asked again, for the best reading that begins with something one can do.

Nothing is replaced here. The model that does the work is told both, and decides."""
from __future__ import annotations

import re

import numpy as np

SHORT = 4  # words. In a longer request the others show what was meant
NEAR = 15.5  # how much less likely, as a logarithm, the other reading may be for the whole phrase. An accent can put the right word
# this far behind, and so are some wrong ones, which is why nothing is replaced: whoever knows the task and the screen decides
STARTS = 4  # beginnings to try
VERBS = frozenset(
    "accept add align answer apply approve archive arrange ask assign attach back block bold book bring build call cancel capture center change "
    "check choose clean clear click close collapse color colour comment compare compose connect continue convert copy correct count create crop cut "
    "decline decrease delete describe disable disconnect dismiss double download drag draw drop duplicate edit email enable enter erase exit expand "
    "explain export fill filter find fix flip fold follow format forward go group hide highlight import increase indent insert install join keep launch leave "
    "list load lock log look lower make mark maximize merge message minimize move mute name open order paste pause pick pin play point post press preview "
    "print pull push put quit raise read redo reduce refresh reject release reload remind remove rename reopen repeat replace reply rerun reset resize restart restore "
    "resume retry return revert rewrite rotate run save scan schedule scroll search select send set share shift show shrink shuffle shut sign skip sort split "
    "start stop submit summarize swap switch tab take tell translate trim turn type underline undo ungroup uninstall unlock unmute unpin update upload use "
    "view wait wrap write zoom".split())
# What a request may also begin with, or an answer: these are left as they were heard
FINE = frozenset(
    "what when where which who why how can could would will should do does did is are am was please yes yeah yep no nope ok okay not don't "
    "now then next also and but or so if after before instead first last actually hey hi hello thanks thank sorry one two three four five six seven "
    "eight nine ten both all none left right up down".split())


def _log(row: np.ndarray) -> np.ndarray:
    top = float(row.max())
    return row - top - float(np.log(np.exp(row - top).sum()))


class Readings:
    def __init__(self, asr) -> None:
        self.asr, self.sound = asr, None
        self.blank = asr._blank_idx
        self.texts = [""] * (max(asr._vocab) + 1)
        for i, t in asr._vocab.items():
            self.texts[i] = t.replace("▁", " ").lower()
        self.starts: dict[str, list[int]] = {}
        self.begins = {(" " + v)[:n] for v in VERBS for n in range(1, len(v) + 2)}
        decoding = asr._decoding

        def kept(encoded, lengths, /, **more):
            self.sound = (encoded, lengths)  # so that another reading doesn't need the slow part again
            return decoding(encoded, lengths, **more)
        asr._decoding = kept

    def _fitting(self, so_far: str) -> list[int]:
        """Tokens that bring what was said nearer to a whole verb."""
        if so_far not in self.starts:
            self.starts[so_far] = [i for i, t in enumerate(self.texts) if t.strip() and so_far + t in self.begins]
        return self.starts[so_far]

    def _path(self, first: int | None, budget: float):
        """The words along one way through the sound and how likely they are. With `first`, it begins with that token and goes on to a verb."""
        encoded, lengths = self.sound
        frames, end = encoded[0], min(int(lengths[0]), encoded.shape[1])
        state, tokens, t, here, score, said, begun = self.asr._create_state(), [], 0, 0, 0.0, "", first is None
        firsts: list[tuple[float, int]] = []
        while t < end and score > budget:
            row, step, after = self.asr._decode(tokens, state, frames[t])
            chance = _log(row)
            token = int(row.argmax())
            if first is None and not tokens and not firsts and token != self.blank:
                firsts = sorted(((float(chance[i]), i) for i in self._fitting("")), reverse=True)[:STARTS]
            if not begun and token != self.blank:
                token, begun = first, True
            elif first is not None and tokens and said not in self.whole:
                able = self._fitting(said)
                best = max(able, key=lambda i: chance[i], default=self.blank)
                token = best if chance[best] > chance[self.blank] - 3 or token != self.blank else self.blank
            score += float(chance[token])
            if token != self.blank:
                state = after
                tokens.append(token)
                said += self.texts[token]
                here += 1
            if step > 0:
                t, here = t + step, 0
            elif token == self.blank or here >= self.asr._max_tokens_per_step:
                t, here = t + 1, 0
        return tokens, score, firsts

    whole = frozenset(" " + v for v in VERBS)

    @staticmethod
    def doubtful(heard: str) -> bool:
        """Short, and neither an instruction nor another usual beginning."""
        words = re.findall(r"[a-z']+", heard.lower())
        return bool(words) and len(words) <= SHORT and words[0] not in VERBS and words[0] not in FINE and not re.search(r"\d", heard)

    def other(self, heard: str) -> tuple[str, float] | None:
        """A reading of the last phrase that begins with a verb, and how much less likely it is. None if there is no need for it, or none is near."""
        if not self.sound or not self.doubtful(heard):
            return None
        _, score, firsts = self._path(None, -1e9)
        best = None
        for chance, token in firsts:
            if chance < -NEAR - 1:
                continue
            tokens, how, _ = self._path(token, score - NEAR if best is None else max(score - NEAR, best[1]))
            text = " ".join("".join(self.texts[t] for t in tokens).split())
            if re.match(r"[a-z]+", text) and re.match(r"[a-z]+", text)[0] in VERBS and how > score - NEAR and (best is None or how > best[1]):
                best = text, how
        return (best[0][:1].upper() + best[0][1:], score - best[1]) if best else None
