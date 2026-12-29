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

    def test_messages_link_to_the_post_on_the_list_page(self):
        when = "2026/12/24 21:00"
        url = "https://example.invalid/repo/2026-12-24-2100/?v=20261220#k=a%2Bb"
        want = "https://example.invalid/repo/posts/?p=2026-12-24-2100#k=a%2Bb"
        self.assertEqual(rj.list_url(url, when), want)
        for msg in (rj.done_message(when, "x", "y", url), rj.ask_message(when, "x", "y", url)):
            self.assertIn("\n" + want, msg)
            self.assertNotIn("?v=", msg)
        # 合言葉なし・空・別の投稿のURL
        self.assertEqual(rj.list_url("https://example.invalid/2026-12-24-2100/", when),
                         "https://example.invalid/posts/?p=2026-12-24-2100")
        self.assertEqual(rj.list_url("", when), "")
        self.assertEqual(rj.list_url(None, when), "")
        other = "https://example.invalid/2026-12-25-2200/#k=x"
        self.assertEqual(rj.list_url(other, when), other)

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


class TestRollback(unittest.TestCase):
    """途中で止まったときに、プレビュー・画像・シートを直す前に戻す部分。"""

    def test_targets_skip_saved_posts(self):
        posts = ["2026/12/21 22:00", "2026/12/24 21:00"]
        done = [{"post_datetime": "2026/12/21 22:00"}]
        self.assertEqual(rj.rollback_targets(posts, done, saved=True), ["2026/12/24 21:00"])
        # 保存できなかったら、直し終わりの印があっても全部戻す
        self.assertEqual(rj.rollback_targets(posts, done, saved=False), posts)

    def test_restore_fields(self):
        before = ["2026/12/21 22:00", "m", "a.jpg", "前のキャプション", "#a", "メモ", "修正依頼", "URL1"]
        now = ["2026/12/21 22:00", "m", "a.jpg", "途中のキャプション", "#a", "メモ", "修正依頼", "URL2"]
        self.assertEqual(rj.restore_fields(before, now), {"caption": "前のキャプション", "preview_url": "URL1"})
        self.assertEqual(rj.restore_fields(before, before), {})
        # 直している間に誰かがステータスを変えたら触らない
        self.assertIsNone(rj.restore_fields(before, now[:6] + ["保留", "URL2"]))

    def test_fail_message_says_rolled_back(self):
        items = [{"post_datetime": "2026/12/24 21:00", "instruction": "x"}]
        self.assertIn("前の状態に戻しています", rj.fail_message(items, rolled_back=True))
        self.assertNotIn("前の状態に戻しています", rj.fail_message(items))

    def test_restore_repo_with_local_origin(self):
        import os
        import subprocess
        import tempfile
        tmp = tempfile.mkdtemp()
        origin, work = os.path.join(tmp, "origin.git"), os.path.join(tmp, "work")

        def git(*a, cwd=work):
            return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

        def write(path, text):
            full = os.path.join(work, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)

        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True)
        subprocess.run(["git", "clone", "-q", origin, work], check=True, capture_output=True)
        git("config", "user.name", "t"); git("config", "user.email", "t@example.invalid")
        git("checkout", "-q", "-b", "main")
        write("generated/2026-12-21-2200/carousel_01.jpg", "前の1")
        write("generated/2026-12-21-2200/carousel_02.jpg", "前の2")
        write("docs/2026-12-21-2200/index.html", "前のプレビュー")
        write("generated/2026-12-24-2100/carousel_01.jpg", "別の投稿")
        git("add", "-A"); git("commit", "-q", "-m", "before"); git("push", "-q", "origin", "main")
        before = git("rev-parse", "HEAD")
        # 直している間の書き換え（create_post.py が API で main に上げる分）
        write("generated/2026-12-21-2200/carousel_01.jpg", "途中の1")
        write("generated/2026-12-21-2200/carousel_03.jpg", "途中で増えた3")
        write("docs/2026-12-21-2200/index.html", "途中のプレビュー")
        write("generated/2026-12-24-2100/carousel_01.jpg", "別の投稿の正しい更新")
        git("add", "-A"); git("commit", "-q", "-m", "midway"); git("push", "-q", "origin", "main")
        git("reset", "-q", "--hard", before)   # 作業中のチェックアウトは古いままでもよい

        cwd = os.getcwd()
        os.chdir(work)
        try:
            changed = rj._restore_repo(before, ["2026-12-21-2200"])
        finally:
            os.chdir(cwd)
        self.assertEqual(sorted(changed), ["docs/2026-12-21-2200/index.html",
                                           "generated/2026-12-21-2200/carousel_01.jpg",
                                           "generated/2026-12-21-2200/carousel_03.jpg"])
        git("fetch", "-q", "origin")
        show = lambda f: git("show", f"origin/main:{f}")
        self.assertEqual(show("generated/2026-12-21-2200/carousel_01.jpg"), "前の1")
        self.assertEqual(show("docs/2026-12-21-2200/index.html"), "前のプレビュー")
        self.assertEqual(show("generated/2026-12-24-2100/carousel_01.jpg"), "別の投稿の正しい更新")
        files = git("ls-tree", "-r", "--name-only", "origin/main", "generated/2026-12-21-2200/").split()
        self.assertNotIn("generated/2026-12-21-2200/carousel_03.jpg", files)
        self.assertEqual(git("worktree", "list").count("\n"), 0)   # 作業ツリーを残さない
        # もう一度呼んでも、戻すものは無い
        os.chdir(work)
        try:
            self.assertEqual(rj._restore_repo(before, ["2026-12-21-2200"]), [])
        finally:
            os.chdir(cwd)


class TestUnsettled(unittest.TestCase):
    """Claude が途中で止まって、done も ask もしていない依頼が残ったとき。"""

    def test_unsettled_and_settled(self):
        mine = [{"row": 10, "post_datetime": "2026/12/25 22:00"},
                {"row": 11, "post_datetime": "2026/12/28 22:00"},
                {"row": 12, "post_datetime": "2026/12/28 22:00"}]
        done = [{"row": 10, "post_datetime": "2026/12/25 22:00"},
                {"row": 11, "post_datetime": "2026/12/28 22:00"}]
        # 12/28 は 12 行目が途中なので、11 行目が done でも保存しない
        self.assertEqual(rj.unsettled_posts(mine, done), {"2026/12/28 22:00"})
        self.assertEqual([d["row"] for d in rj.settled_done(mine, done)], [10])
        # 全部 done なら全部保存してよい
        done.append({"row": 12, "post_datetime": "2026/12/28 22:00"})
        self.assertEqual(len(rj.settled_done(mine, done)), 3)

    def test_ask_blocks_saving_same_post(self):
        # 12/28 の 11 行目は done、12 行目は ask（_mine からは外れる）。12 行目の書きかけが混ざるかもしれないので保存しない
        mine = [{"row": 10, "post_datetime": "2026/12/25 22:00"},
                {"row": 11, "post_datetime": "2026/12/28 22:00"}]
        done = [{"row": 10, "post_datetime": "2026/12/25 22:00"},
                {"row": 11, "post_datetime": "2026/12/28 22:00"}]
        asks = [{"row": 12, "post_datetime": "2026/12/28 22:00"}]
        self.assertEqual([d["row"] for d in rj.settled_done(mine, done, asks)], [10])
        # 保存されなかった 12/28 は、rollback で直す前に戻す
        saved = rj.settled_done(mine, done, asks)
        self.assertEqual(rj.rollback_targets(["2026/12/25 22:00", "2026/12/28 22:00"], saved, saved=True),
                         ["2026/12/28 22:00"])

    def test_last_words(self):
        data = [{"type": "system"}, {"type": "assistant"},
                {"type": "result", "result": "grep が使えないので\n止めました"}]
        self.assertEqual(rj.last_words(data), "grep が使えないので 止めました")
        self.assertEqual(rj.last_words([]), "")
        self.assertEqual(len(rj.last_words({"type": "result", "result": "あ" * 300})), 151)


if __name__ == "__main__":
    unittest.main()
