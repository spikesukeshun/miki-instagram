"""投稿の一覧ページ（docs/posts/）と、その受け口（apps_script/approval.gs）のテスト。ネットワークには出ない。"""
import json
import os
import re
import shutil
import subprocess
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "..", "docs", "posts", "index.html")
KEY = "test-secret-key-123"


def at(days):
    d = datetime.now() + timedelta(days=days)
    return d.strftime("%Y/%m/%d 21:00"), d.strftime("%Y-%m-%d-2100")


def row(days, status):
    dt, slug = at(days)
    return [dt, "美容情報", f"{slug}/carousel_01.jpg,{slug}/carousel_02.jpg", "本文\n2行目", "#tag", "メモ", status,
            f"https://example.github.io/{slug}/?v=1#k={KEY}"]


@unittest.skipUnless(shutil.which("node"), "node が無い")
class ApprovalListTest(unittest.TestCase):
    def run_gs(self, rows, calls, **extra):
        env = dict(os.environ, TZ="Asia/Tokyo")
        out = subprocess.run(["node", os.path.join(HERE, "approval_gs_harness.js")], text=True, env=env,
                             input=json.dumps({"key": KEY, "rows": rows, "calls": calls, **extra}),
                             capture_output=True, check=True)
        return json.loads(out.stdout)

    def test_list_needs_key(self):
        for bad in ({}, {"key": "wrong"}):
            r = self.run_gs([row(3, "確認待ち")], [dict(action="list", **bad)])["results"][0]
            self.assertEqual(r, {"ok": False, "error": "合言葉が違います"})

    def test_list_contents(self):
        rows = [row(5, "承認済み"), row(3, "確認待ち"), row(-2, "投稿済み"), row(-3, "確認待ち"), row(-40, "保留")]
        out = self.run_gs(rows, [{"action": "list", "key": KEY}])
        posts = out["results"][0]["posts"]
        self.assertEqual([p["slug"] for p in posts], [at(-3)[1], at(3)[1], at(5)[1]])
        self.assertEqual([p["past"] for p in posts], [True, False, False])
        self.assertEqual(len(posts[1]["files"]), 2)
        self.assertNotIn(KEY, json.dumps(out["results"]))
        self.assertEqual(out["rows"], rows)   # 読むだけ

    def test_approve_and_stale(self):
        slug = at(3)[1]
        ls = {"action": "list", "key": KEY}
        ok = {"action": "approve", "key": KEY, "slug": slug, "rev": "LAST"}
        out = self.run_gs([row(3, "確認待ち")], [ls, ok])
        self.assertTrue(out["results"][1]["ok"])
        self.assertEqual(out["rows"][0][6], "承認済み")
        # 一覧を開いたあとに本文が変わったら承認しない
        out = self.run_gs([row(3, "確認待ち")], [ls, {"edit": [0, 3, "別の本文"]}, dict(ok)])
        self.assertTrue(out["results"][1]["stale"])
        self.assertEqual(out["rows"][0][6], "確認待ち")
        # プレビューページ（rev を送らない）は今までどおり
        out = self.run_gs([row(3, "確認待ち")], [{"action": "approve", "key": KEY, "slug": slug}])
        self.assertTrue(out["results"][0]["ok"])

    def test_hold_revise_and_guards(self):
        slug = at(3)[1]
        base = {"key": KEY, "slug": slug}
        out = self.run_gs([row(3, "確認待ち")], [
            dict(base, action="hold"), dict(base, action="revise", text="直して"), dict(base, action="approve")])
        self.assertEqual([r["ok"] for r in out["results"]], [True, True, False])
        self.assertEqual(out["revise"][0][2], "直して")
        out = self.run_gs([row(-3, "確認待ち")], [{"key": KEY, "slug": at(-3)[1], "action": "approve"}])
        self.assertFalse(out["results"][0]["ok"])

    def test_busy_lock_returns_message(self):
        out = self.run_gs([row(3, "確認待ち")], [{"key": KEY, "slug": at(3)[1], "action": "approve"}], locked=True)
        self.assertIn("混み合って", out["results"][0]["error"])
        self.assertEqual(out["rows"][0][6], "確認待ち")


class PostsPageTest(unittest.TestCase):
    def setUp(self):
        with open(PAGE, encoding="utf-8") as f:
            self.html = f.read()

    def test_public_page_has_no_secret_or_post_data(self):
        self.assertIn('content="noindex, nofollow"', self.html)
        self.assertRegex(self.html, r'var API = "https://script\.google\.com/macros/s/[\w-]+/exec"')
        self.assertIsNone(re.search(r"#k=[\w-]{8,}", self.html))
        key = os.getenv("APPROVAL_KEY", "").strip()
        self.assertFalse(key and key in self.html, "合言葉がページに入っている")

    def test_key_can_be_pasted(self):
        # ホーム画面のアイコンには URL の合言葉が引き継がれないことがある（2026-12-29）
        self.assertIn('id="setup-key" type="password"', self.html)
        self.assertIn('return askKey("※合言葉が違います', self.html)
        ask = self.html.split("function askKey(note) {")[1].split("\n  }\n")[0]
        for part in ("views", "materials", "revise", "detail", "bar"):   # 聞いている間は中身を出さない
            self.assertIn(f'$("{part}").hidden', ask)

    def test_sheet_text_is_never_read_as_html(self):
        self.assertNotIn("innerHTML", self.html)


if __name__ == "__main__":
    unittest.main()
