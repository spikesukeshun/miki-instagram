import unittest
from datetime import date

import token_reminder as tr


class TestTokenReminder(unittest.TestCase):
    def test_due_items(self):
        today = date(2027, 11, 25)
        env = {"EXPIRY_CLAUDE_TOKEN": "2027-12-20", "EXPIRY_DISPATCH_TOKEN": "2028-06-01"}
        got = tr.due_items(env, today)
        self.assertEqual([(n[:6], left) for n, left, _ in got], [("Claude", 25)])
        self.assertEqual(tr.due_items(env, date(2027, 11, 1)), [])   # 49日前はまだ知らせない

    def test_missing_or_expired(self):
        got = tr.due_items({"EXPIRY_CLAUDE_TOKEN": "2027-01-01"}, date(2027, 2, 1))
        self.assertEqual([left for _, left, _ in got], [-31, None])
        msg = tr.message(got)
        self.assertIn("期限切れ", msg)
        self.assertIn("未設定", msg)
        self.assertIn("claude setup-token", msg)


if __name__ == "__main__":
    unittest.main()
