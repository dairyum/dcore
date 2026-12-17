import ast
import unittest
from pathlib import Path
from types import SimpleNamespace


class PolygonAliasTests(unittest.TestCase):
    def resolve(self, requested, tokens):
        # Exercise the command's lookup without starting its network services.
        source = Path(__file__).resolve().parents[1] / "cogs" / "deposit.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        command = next(node for node in ast.walk(tree)
                       if isinstance(node, ast.AsyncFunctionDef) and node.name == "deposit")
        start = next(i for i, node in enumerate(command.body)
                     if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                     and node.targets[0].id == "token")
        lookup = ast.Module(body=command.body[start:start + 3], type_ignores=[])
        namespace = {"token": requested, "self": SimpleNamespace(bot=SimpleNamespace(tokens=tokens))}
        exec(compile(lookup, str(source), "exec"), namespace)
        return namespace["token"], namespace["token_info"]

    def test_both_aliases_resolve_existing_matic(self):
        native = {"symbol": "MATIC", "blockchain": "polygon"}
        for requested in ("POL", "MATIC", " pol ", "matic"):
            self.assertEqual(self.resolve(requested, [native]), ("MATIC", native))

    def test_both_aliases_resolve_existing_pol(self):
        native = {"symbol": "POL", "blockchain": "polygon", "contract": None}
        for requested in ("POL", "MATIC"):
            self.assertEqual(self.resolve(requested, [native]), ("POL", native))

    def test_native_polygon_preferred_over_other_network(self):
        other = {"symbol": "POL", "blockchain": "ethereum", "contract": "0x123"}
        native = {"symbol": "MATIC", "blockchain": "polygon"}
        self.assertEqual(self.resolve("POL", [other, native]), ("MATIC", native))

    def test_other_token_unchanged(self):
        token = {"symbol": "NANO", "blockchain": "nano"}
        self.assertEqual(self.resolve("nano", [token]), ("NANO", token))

    def test_missing_polygon_not_invented(self):
        self.assertEqual(self.resolve("POL", []), ("POL", None))


if __name__ == "__main__":
    unittest.main()
