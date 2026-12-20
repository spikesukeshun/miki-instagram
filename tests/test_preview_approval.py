"""プレビューの承認ボタン（register_post.py）のテスト。ネットワークには出ない。"""
import unittest
from unittest import mock

import register_post as rp

KEY = "test-secret-key-123"
URL = "https://script.google.com/macros/s/EXAMPLE/exec"


def page(**kw):
    return rp.generate_preview_html(["2026-12-21-2200/carousel_01.jpg"], "本文", "#tag",
                                    "2026/12/21 22:00", ref="abc", version="1", **kw)


class ApprovalBarTest(unittest.TestCase):
    def test_bar_appears_with_endpoint(self):
        html = page(approval_url=URL)
        self.assertIn('id="approval-bar"', html)
        self.assertIn(URL, html)
        self.assertIn('"slug": "2026-12-21-2200"', html)
        self.assertIn("承認する", html)
        self.assertIn("保留にする", html)
        self.assertIn("修正を頼む", html)
        self.assertIn('id="revise-text"', html)
        self.assertIn('send("revise"', html)
        # 確認の文の改行は JS の \\n のまま（本物の改行になると script が壊れる）
        self.assertIn("修正を頼みますか？\\n直し終わるまで", html)
        self.assertIn('status === "修正依頼"', html)

    def test_no_bar_without_endpoint(self):
        html = page(approval_url="")
        self.assertNotIn('id="approval-bar"', html)
        self.assertIn("ステータス欄を", html)

    def test_key_never_written_into_page(self):
        with mock.patch.object(rp, "APPROVAL_WEBAPP_URL", URL), mock.patch.object(rp, "APPROVAL_KEY", KEY):
            html = page()
        self.assertIn('id="approval-bar"', html)
        self.assertNotIn(KEY, html)

    def test_sheet_url_carries_key_only_when_enabled(self):
        u = "https://example.github.io/x/2026-12-21-2200/?v=1"
        with mock.patch.object(rp, "APPROVAL_WEBAPP_URL", URL), mock.patch.object(rp, "APPROVAL_KEY", KEY):
            self.assertEqual(rp.sheet_preview_url(u), u + "#k=" + KEY)
        with mock.patch.object(rp, "APPROVAL_WEBAPP_URL", ""), mock.patch.object(rp, "APPROVAL_KEY", KEY):
            self.assertEqual(rp.sheet_preview_url(u), u)
        with mock.patch.object(rp, "APPROVAL_WEBAPP_URL", URL), mock.patch.object(rp, "APPROVAL_KEY", ""):
            self.assertEqual(rp.sheet_preview_url(u), u)


if __name__ == "__main__":
    unittest.main()
