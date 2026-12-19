import ast
import unittest
from pathlib import Path


class SlashBudgetTests(unittest.TestCase):
    def test_budget_and_essential_commands(self):
        roots = set()
        text_commands = set()
        cogs = Path(__file__).resolve().parents[1] / "cogs"
        for path in cogs.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for decorator in node.decorator_list:
                    if not isinstance(decorator, ast.Call) or not isinstance(decorator.func, ast.Attribute):
                        continue
                    kind = decorator.func.attr
                    if kind not in ("hybrid_command", "hybrid_group", "command", "group"):
                        continue
                    name = next((kw.value.value for kw in decorator.keywords
                                 if kw.arg == "name" and isinstance(kw.value, ast.Constant)), node.name)
                    enabled = not any(kw.arg == "with_app_command" and isinstance(kw.value, ast.Constant)
                                      and kw.value.value is False for kw in decorator.keywords)
                    if kind in ("hybrid_command", "hybrid_group") and enabled:
                        roots.add(name)
                    elif kind in ("command", "group"):
                        text_commands.add(name)
        # Discord's global CHAT_INPUT limit. These three groups use the final
        # slots so earlier top-level commands keep their existing names.
        self.assertLessEqual(len(roots), 100, f"Slash budget exceeded: {len(roots)} roots")
        self.assertTrue({"deposit", "withdraw", "register", "balance", "tip", "pay", "mine", "help", "social"} <= roots)
        self.assertTrue({"agenda", "challenge", "session", "poll", "achievements", "budget"} <= roots)
        self.assertTrue({"feedback", "checklist", "showcase"} <= roots)
        converted = {"hug", "pet", "kiss", "meme", "card", "qr", "rank", "leaderboard",
                     "servers", "earns", "ratelimit_status", "compare", "sales"}
        self.assertTrue(converted <= text_commands)
        self.assertFalse(converted & roots)
        new_text = {"access", "quiet", "checkin", "incident", "wallet_history", "wallet_health",
                    "cart", "preview", "auction", "coupon", "listuntil"}
        new_text.update({"wax", "resources", "ram", "tx", "contract", "holders", "tokencheck", "pools",
                         "slippage", "permissions", "jobs", "bounty", "partners", "snapshot", "governance",
                         "fundraise", "translate", "gamestatus", "verify", "roadmap"})
        self.assertTrue(new_text <= text_commands)
        self.assertFalse(new_text & roots)
        print(f"Slash roots: {len(roots)} / 100; {len(converted)} secondary commands are text-only")


if __name__ == "__main__":
    unittest.main()
