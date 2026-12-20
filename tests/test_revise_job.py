"""revise_job.py（プレビューからの修正依頼）の、シートやLINEを触らない部分のテスト。"""
import unittest

import revise_job as rj


class TestReviseJob(unittest.TestCase):
    def test_pending_requests_picks_only_open_rows(self):
        rows = [
            ["受付日時", "投稿日時", "指示", "状態", "メモ"],
            ["2026/12/20 10:00", "2026/12/21 22:00", "2枚目を短く", "受付", ""],
            ["2026/12/20 10:05", "2026/12/24 21:00", "済んだ依頼", "完了", "直しました"],
            ["2026/12/20 10:06", "2026/12/25 22:00", "途中の依頼", "処理中"],
            ["2026/12/20 10:07", "", "日時なし", "受付", ""],
            ["2026/12/20 10:08", "2026/12/28 22:00", "", "受付", ""],
        ]
        got = rj.pending_requests(rows)
        self.assertEqual([x["row"] for x in got], [2, 4])
        self.assertEqual(got[0]["post_datetime"], "2026/12/21 22:00")
        self.assertEqual(got[1]["state"], "処理中")

    def test_labels(self):
        self.assertEqual(rj.slug_of("2026/12/21 22:00"), "2026-12-21-2200")
        self.assertEqual(rj.label_of("2026/12/21 22:00"), "12/21（月）22:00")
        self.assertEqual(rj.label_of("2027/01/15 22:00"), "1/15（金）22:00")

    def test_messages(self):
        url = "https://example.invalid/x/"
        done = rj.done_message("2026/12/24 21:00", "タイトルを変えて", "2枚目のタイトルを変えました", url)
        self.assertIn("修正が終わりました", done)
        self.assertIn("12/24（木）21:00", done)
        self.assertIn(url, done)
        self.assertIn("承認する", done)
        ask = rj.ask_message("2026/12/24 21:00", "もっと可愛く", "どちらにしますか？", url)
        self.assertIn("確認させてください", ask)
        self.assertIn("修正を頼む", ask)
        fail = rj.fail_message([{"post_datetime": "2026/12/24 21:00", "instruction": "x" * 100}])
        self.assertIn("自動では投稿されません", fail)

    def test_short(self):
        self.assertEqual(rj.short("a\n b", 10), "a b")
        self.assertEqual(rj.short("あ" * 12, 10), "あ" * 10 + "…")


if __name__ == "__main__":
    unittest.main()
