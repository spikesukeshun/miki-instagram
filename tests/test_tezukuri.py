"""手づくりデザイン（post_style="tezukuri"）の入力チェックの回帰テスト。

  python3 -m unittest tests/test_tezukuri.py

描画（Chrome）は呼ばない。content.json の形の誤りが、背景を落とす前に止まることを確かめる。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from review_post import (  # noqa: E402
    TEZUKURI_DESIGN_TYPES, VALID_CTA_LAYOUTS, VALID_SLIDE_TYPES, check_tezukuri_design,
)
from tezukuri_render import validate_post, validate_slide  # noqa: E402

CTA = {"type": "cta", "title": "MIKI指名 Instagram限定20%OFF\n（VIPコースのみ）",
       "body": "MIKIにお任せください。", "subtitle": "x"}


def ok_post(design):
    first = {
        "pen": {"type": "pen_cover", "title": "表紙", "mark": "ox"},
        "dayori": {"type": "dayori_text", "title": "題", "text": "本文"},
        "memo": {"type": "memo_text", "title": "題", "text": "本文"},
    }[design]
    return [first, dict(CTA, layout=design)]


class TezukuriTest(unittest.TestCase):
    def test_all_types_are_known_slide_types(self):
        for types in TEZUKURI_DESIGN_TYPES.values():
            for t in types:
                self.assertIn(t, VALID_SLIDE_TYPES)
        for d in TEZUKURI_DESIGN_TYPES:
            self.assertIn(d, VALID_CTA_LAYOUTS)

    def test_valid_posts_pass(self):
        for d in TEZUKURI_DESIGN_TYPES:
            validate_post(ok_post(d))

    def test_mixed_designs_are_rejected(self):
        slides = [{"type": "pen_cover", "title": "表紙", "mark": "ox"}, dict(CTA, layout="memo")]
        with self.assertRaises(ValueError):
            validate_post(slides)
        self.assertTrue(any(not ok for ok, _ in check_tezukuri_design(slides)))

    def test_cta_must_use_design_layout(self):
        with self.assertRaises(ValueError):
            validate_post([{"type": "pen_cover", "title": "表紙", "mark": "ox"}, dict(CTA, layout="photo")])

    def test_design_layout_only_in_tezukuri_posts(self):
        from create_post import resolve_post_style
        from review_post import check_slides
        slides = [{"type": "text", "title": "t", "text": "本文"}, dict(CTA, layout="pen")]
        with self.assertRaises(ValueError):
            resolve_post_style({"post_style": "standard", "slides": slides})
        self.assertTrue(any(not ok and "tezukuri" in msg for ok, msg in check_slides(slides, "standard")))

    def test_photo_filename_is_not_body_text(self):
        from review_post import check_slides
        slides = [{"type": "pen_text", "title": "題", "text": "私の話", "reuse_filename": "施術着MIKI①",
                   "bg_strategy": "edit", "reuse_source": "drive", "reuse_theme": "lifestyle"},
                  dict(CTA, layout="pen")]
        self.assertFalse(any(not ok and "MIKI" in msg for ok, msg in check_slides(slides, "tezukuri")))
        slides[0]["text"] = "MIKIの話"
        self.assertTrue(any(not ok and "MIKI" in msg for ok, msg in check_slides(slides, "tezukuri")))

    def test_required_fields(self):
        with self.assertRaises(ValueError):
            validate_slide({"type": "pen_cover", "mark": "ox"}, 1)          # title なし
        with self.assertRaises(ValueError):
            validate_slide({"type": "pen_cover", "title": "t", "mark": "circle"}, 1)  # mark_box なし
        with self.assertRaises(ValueError):
            validate_slide({"type": "dayori_cover", "title": "t"}, 1)       # variant なし
        with self.assertRaises(ValueError):
            validate_slide({"type": "dayori_cover", "variant": "zzz", "title": "t"}, 1)

    def test_item_limits(self):
        with self.assertRaises(ValueError):
            validate_slide({"type": "pen_paper", "title": "t", "items": ["a"] * 5}, 1)
        with self.assertRaises(ValueError):
            validate_slide({"type": "dayori_manga", "panels": [{"text": "a"}] * 3}, 1)


if __name__ == "__main__":
    unittest.main()
