"""A second function with the same name silently replaces the first one, and so does a value kept under a method's name."""
import ast
from pathlib import Path

import pytest

import flugs

FILES = sorted(Path(flugs.__file__).parent.glob("*.py"))


@pytest.mark.parametrize("file", FILES, ids=lambda f: f.stem)
def test_no_name_is_used_twice(file):
    wrong = []
    for holder in ast.walk(ast.parse(file.read_text("utf-8"))):
        if not isinstance(holder, (ast.ClassDef, ast.Module)):
            continue
        made: dict[str, ast.AST] = {}
        for f in holder.body:
            if isinstance(f, (ast.FunctionDef, ast.ClassDef)):
                again = any(isinstance(d, ast.Attribute) and d.attr in ("setter", "getter", "deleter", "register") for d in f.decorator_list)
                if f.name in made and not again:
                    wrong.append(f"{f.name}, lines {made[f.name].lineno} and {f.lineno}")
                made[f.name] = f
        if isinstance(holder, ast.ClassDef):
            for node in ast.walk(holder):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else []
                for t in [x for target in targets for x in (target.elts if isinstance(target, ast.Tuple) else [target])]:
                    if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name) and t.value.id == "self" and isinstance(made.get(t.attr), ast.FunctionDef):
                        wrong.append(f"self.{t.attr} set in line {t.lineno}, a method since line {made[t.attr].lineno}")
    assert not wrong
