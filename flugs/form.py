"""The form of a reply, as a grammar that the model server itself keeps to: one action per line, each a whole JSON object with a known name.
Then a reply can't break off in the middle of an action or fall into another way of writing. vLLM and SGLang can both do this. Others
take no notice of it without a word, so check.py finds out by asking for something that no model would say by itself."""
from __future__ import annotations

import re
from functools import lru_cache

FIELD = {"vllm": lambda grammar: {"structured_outputs": {"grammar": grammar}}, "sglang": lambda grammar: {"ebnf": grammar}}
OBJECTS = re.compile(r"structured|guided|grammar|ebnf|xgrammar|guidance|outlines", re.I)  # in a refusal
ALSO = ("called", "guide", "say")  # shown only when they are needed, or simply understood
PROBE, PROOF = 'root ::= "zq" [0-9] [0-9] [0-9] [0-9] "kv"', re.compile(r"\s*zq\d{4}kv\s*")

GRAMMAR = r'''root ::= action ("\n" action)* "\n"?
action ::= "{\"do\":" sp "\"" verb "\"" ("," sp pair)* "}"
verb ::= VERBS
pair ::= string ":" sp value
value ::= object | array | string | number | "true" | "false" | "null"
object ::= "{" sp (pair ("," sp pair)* sp)? "}"
array ::= "[" sp (value ("," sp value)* sp)? "]"
string ::= "\"" char* "\""
char ::= [^\"\\\r\n] | "\\" escape
escape ::= ["\\/bfnrt] | "u" hex hex hex hex
hex ::= [0-9a-fA-F]
number ::= "-"? [0-9]+ ("." [0-9]+)?
sp ::= " "?'''


@lru_cache
def grammar(actions: str) -> str:
    """For the actions that these instructions show."""
    verbs = sorted({*re.findall(r'^\{"do":"(\w+)"', actions, re.M), *ALSO})
    return GRAMMAR.replace("VERBS", " | ".join(f'"{v}"' for v in verbs))
