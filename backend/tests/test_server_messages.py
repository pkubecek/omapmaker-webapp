"""Každá hláška serveru, kterou uvidí uživatel, musí mít překlad ve frontend/src/locales/server.json."""
import ast
import json
import re
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DICTIONARY = BACKEND.parent / "frontend" / "src" / "locales" / "server.json"

CALLBACKS = {"cb", "_cb", "tcb", "progress_cb", "_cancelled_state", "_final"}
STATE_KEYS = {"step", "error"}


def template(node):
    """Text s {} místo proměnných, nebo None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return (template(node.left) or "{}") + (template(node.right) or "{}")
    if isinstance(node, ast.Subscript):   # f"..."[:240]
        return template(node.value)
    return None


def messages(tree):
    for node in ast.walk(tree):
        found = []
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if name in CALLBACKS:
                found = list(node.args)
            elif name.endswith("Error") or name == "HTTPException":
                found = node.args + [k.value for k in node.keywords if k.arg == "detail"]
        elif isinstance(node, ast.Dict):
            found = [v for k, v in zip(node.keys, node.values)
                     if isinstance(k, ast.Constant) and k.value in STATE_KEYS]
        for value in found:
            options = [value.body, value.orelse] if isinstance(value, ast.IfExp) else [value]
            for option in options:
                text = template(option)
                if text and re.search(r"[^\W\d_]{2}", text.replace("{}", "")):
                    yield option.lineno, text.strip()


@unittest.skipUnless(DICTIONARY.exists(), "frontend není k dispozici")
class ServerMessagesTest(unittest.TestCase):
    def setUp(self):
        self.dictionary = json.loads(DICTIONARY.read_text("utf-8"))

    def test_every_message_is_translated(self):
        states = {"cancelled", "error"}   # hodnoty stavu, ne texty
        missing = []
        for path in sorted((BACKEND / "app").rglob("*.py")):
            for line, text in messages(ast.parse(path.read_text("utf-8"))):
                if text not in self.dictionary["en"] and text not in states:
                    missing.append(f"{path.relative_to(BACKEND)}:{line} {text}")
        self.assertEqual(missing, [], "\n".join(missing))

    def test_placeholders_match(self):
        for lang, texts in self.dictionary.items():
            for source, target in texts.items():
                self.assertEqual(source.count("{}"), target.count("{}"), f"{lang}: {source}")


if __name__ == "__main__":
    unittest.main()
