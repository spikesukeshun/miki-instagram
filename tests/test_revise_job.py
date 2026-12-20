"""revise_job.py（プレビューからの修正依頼）の、シートやLINEを触らない部分のテスト。"""
import unittest
from datetime import datetime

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
        self.assertEqual(got[1]["note"], "")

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
        self.assertIn("自動で投稿されることはありません", fail)

    def test_finish_decision(self):
        now = datetime(2026, 12, 20, 12, 0, tzinfo=rj.JST)
        future, past = "2026/12/21 22:00", "2026/12/20 11:00"
        self.assertEqual(rj.finish_decision("修正依頼", future, now, False), ("done", "修正済み（確認待ち）", ""))
        # 同じ投稿にまだ依頼が残っている → 「修正依頼」のまま（承認させない）
        self.assertEqual(rj.finish_decision("修正依頼", future, now, True)[:2], ("keep", None))
        # 投稿済み・手で変えた・行が無い・日時を過ぎた → 触らない
        for status, dt in [("投稿済み", future), ("承認済み", future), (None, future), ("修正依頼", past)]:
            self.assertEqual(rj.finish_decision(status, dt, now, False)[:2], ("fail", None), (status, dt))

    def test_fail_message_shows_reason(self):
        msg = rj.fail_message([{"post_datetime": "2026/12/24 21:00", "instruction": "x", "reason": "投稿日時を過ぎていた"}])
        self.assertIn("投稿日時を過ぎていた", msg)

    def test_open_after_and_superseded(self):
        reqs = [
            {"row": 2, "post_datetime": "A", "state": "要確認"},
            {"row": 3, "post_datetime": "A", "state": "処理中"},
            {"row": 4, "post_datetime": "A", "state": "処理中"},
            {"row": 5, "post_datetime": "B", "state": "受付"},
            {"row": 6, "post_datetime": "A", "state": "完了"},
        ]
        # 同じ投稿の2件（3,4行目）をまとめて終えた → 後ろに未解決なし、前の「要確認」は閉じてよい
        self.assertFalse(rj.open_after(reqs, "A", 4))
        self.assertEqual([x["row"] for x in rj.superseded(reqs, "A", 4, {3, 4})], [2])
        # 後ろに「要確認」が残っていたら、まだ承認させない
        reqs.append({"row": 7, "post_datetime": "A", "state": "要確認"})
        self.assertTrue(rj.open_after(reqs, "A", 4))

    def test_short(self):
        self.assertEqual(rj.short("a\n b", 10), "a b")
        self.assertEqual(rj.short("あ" * 12, 10), "あ" * 10 + "…")


if __name__ == "__main__":
    unittest.main()
