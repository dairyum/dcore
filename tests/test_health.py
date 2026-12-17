import unittest

from cogs.health import in_quiet, due_types, reminder_text, TIPS, TYPES


class QuietHoursTests(unittest.TestCase):
    def test_normal_window(self):
        self.assertTrue(in_quiet(12, 9, 17))
        self.assertFalse(in_quiet(20, 9, 17))
        self.assertTrue(in_quiet(9, 9, 17))    # inicio inclusivo
        self.assertFalse(in_quiet(17, 9, 17))  # fin exclusivo

    def test_window_across_midnight(self):
        self.assertTrue(in_quiet(23, 23, 7))
        self.assertTrue(in_quiet(2, 23, 7))
        self.assertTrue(in_quiet(6, 23, 7))
        self.assertFalse(in_quiet(7, 23, 7))
        self.assertFalse(in_quiet(10, 23, 7))

    def test_disabled_window(self):
        self.assertFalse(in_quiet(5, 0, 0))


class DueTypesTests(unittest.TestCase):
    def test_only_elapsed_and_enabled(self):
        now = 1_000_000
        sub = {
            "interval_minutes": 60,
            "break": True,
            "water": True,
            "stretch": False,
            "last_sent": {"break": now - 3601, "water": now - 10},
        }
        self.assertEqual(due_types(sub, now), ["break"])

    def test_all_due_when_never_sent(self):
        sub = {"interval_minutes": 60, "break": True, "water": True, "stretch": True, "last_sent": {}}
        self.assertEqual(set(due_types(sub, 1_000_000)), set(TYPES))

    def test_none_due_when_recent(self):
        now = 1_000_000
        sub = {"interval_minutes": 60, "break": True, "last_sent": {"break": now - 5}}
        self.assertEqual(due_types(sub, now), [])


class ReminderTextTests(unittest.TestCase):
    def test_known_and_unknown(self):
        for t in TYPES:
            self.assertIn(reminder_text(t), TIPS[t])
        self.assertTrue(reminder_text("nope"))


if __name__ == "__main__":
    unittest.main()
