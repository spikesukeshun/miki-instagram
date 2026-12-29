"""素材の台帳（materials.py）・受け口・素材タブのテスト。ネットワークには出ない。"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
import unittest
from unittest import mock

import create_post
import materials as mt

HERE = os.path.dirname(os.path.abspath(__file__))
KEY = "test-secret-key-123"


def f(id, name, theme="menu", md5=None, mime="image/jpeg", **kw):
    return dict(id=id, name=name, theme=theme, md5Checksum=md5 or id, mimeType=mime, createdTime="2026-05-08T00:00:00Z", **kw)


class LedgerTest(unittest.TestCase):
    def test_uses_from_contents(self):
        with tempfile.TemporaryDirectory() as d:
            def put(name, **c):
                with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
                    json.dump(c, fh)
                return os.path.join(d, name)
            s = [{"reuse_source": "drive", "reuse_theme": "menu", "reuse_filename": unicodedata.normalize("NFD", "ドレス.JPG")}] * 2
            paths = [put("content_2027-01-07-2100.json", menu="自己紹介", slides=s),
                     put("content_20.json", slides=s), put("content_bad.json", slides=None)]
            keys, uses = mt.read_uses(paths)
        self.assertEqual(keys, {"2027-01-07", "content_20"})
        self.assertEqual(uses, {("menu", "ドレス.JPG"): {"2027-01-07": "自己紹介", "content_20": ""}})

    def test_merge_replaces_current_and_keeps_old(self):
        old = {"2026-09-03": "昔", "2027-01-07": "差し替え前"}
        self.assertEqual(mt.merge_uses(old, {"2027-01-07"}, {}), {"2026-09-03": "昔"})

    def test_unique_files(self):
        out = mt.unique_files([f("1", "a.jpg", md5="x"), f("2", "a.jpg", md5="x"), f("3", "b.jpg"), f("4", "b.jpg"),
                               f("5", "a.jpg", theme="bridal", md5="x")])
        self.assertEqual([(x["id"], x["same_name"]) for x in out], [("1", False), ("3", True), ("4", True), ("5", False)])

    class Tab:
        """シートの代わり。rows は2行目から。"""
        def __init__(self, rows):
            self.rows, self.row_count = [list(x) for x in rows], len(rows) + 1

        def get(self, _):
            return [x[:7] for x in self.rows]

        def add_rows(self, n):
            self.rows += [[""] * 8 for _ in range(n)]
            self.row_count += n

        def batch_update(self, updates, value_input_option):
            for u in updates:
                n = int(re.match(r"A(\d+):", u["range"]).group(1)) - 2
                self.rows[n][:len(u["values"][0])] = u["values"][0]

    def write(self, tab, files, keys=(), uses=None):
        with contextlib.redirect_stdout(io.StringIO()):
            mt.write_ledger(tab, files, set(keys), uses or {}, lambda x: "T" + x["id"])

    def test_ledger_never_moves_rows(self):
        tab = self.Tab([])
        self.write(tab, [f("1", "a"), f("2", "b"), f("3", "c")], ["k"], {("menu", "b"): {"k": "紹介"}})
        self.assertEqual([r[0] for r in tab.rows], ["1", "2", "3"])
        self.assertEqual(json.loads(tab.rows[1][5]), {"k": "紹介"})
        tab.rows[2][6] = "NG"
        self.write(tab, [f("1", "a"), f("3", "c")])
        self.assertEqual([(r[0], r[6], r[7]) for r in tab.rows], [("1", "", "T1"), ("", "", ""), ("3", "NG", "T3")])
        self.write(tab, [f("1", "a"), f("3", "c"), f("4", "d"), f("5", "e")])
        self.assertEqual([r[0] for r in tab.rows], ["1", "4", "3", "5"])
        self.assertEqual(tab.rows[2][6], "NG")

    def test_ng_survives_duplicate_and_reupload(self):
        tab = self.Tab([["2", "a", "menu", "2026-05-08", "", "{}", "NG", "T2"]])
        self.write(tab, [f("1", "a", md5="x"), f("2", "a", md5="x")])
        self.assertEqual([(r[0], r[6]) for r in tab.rows], [("2", "NG")])
        self.write(tab, [f("9", "a")])
        self.assertEqual([(r[0], r[6]) for r in tab.rows], [("", ""), ("9", "NG")])

    def test_unreadable_folder_changes_nothing(self):
        rows = [["1", "a", "menu", "", "", "{}", "", "T"], ["2", "v", "video", "", "", "{}", "NG", "T"]]
        for files in ([], [f("1", "a")]):
            tab = self.Tab(rows)
            with self.assertRaises(SystemExit):
                self.write(tab, files)
            self.assertEqual(tab.rows, rows)

    def test_row_keeps_drive_name_and_length(self):
        name = unicodedata.normalize("NFD", "ドレス.JPG")
        self.assertEqual(mt.row_of({**f("1", name), "same_name": False}, {}, "T")[:5], ["1", name, "menu", "2026-05-08", ""])
        v = {**f("2", "v.MOV", mime="video/quicktime", videoMediaMetadata={"durationMillis": "65000"}), "same_name": True}
        self.assertEqual(mt.length_of(v), "1:05")

    def test_ng_photo_stops_create_post(self):
        slides = [{"reuse_source": "drive", "reuse_theme": "menu", "reuse_filename": unicodedata.normalize("NFD", "ドレス.JPG")}]
        with mock.patch.object(mt, "ng_photos", return_value={("menu", "ドレス.JPG")}):
            with self.assertRaisesRegex(ValueError, "使用NG"):
                create_post.stop_if_ng_photo(slides)
        with mock.patch.object(mt, "ng_photos", return_value={("bridal", "ドレス.JPG")}):
            create_post.stop_if_ng_photo(slides)
        with mock.patch.object(mt, "ng_photos", side_effect=RuntimeError):
            create_post.stop_if_ng_photo(slides)   # 読めないだけでは止めない


@unittest.skipUnless(shutil.which("node"), "node が無い")
class ReceiverTest(unittest.TestCase):
    ROWS = [["a", "a.jpg", "menu", "2026-05-08", "", '{"2026-09-03":"美容","2027-01-07":"紹介"}', "", "TA"],
            ["b", "b.jpg", "menu", "2026-05-09", "", "", "NG", "TB"],
            ["c", "c.MOV", "video", "2026-05-10", "0:12", "{}", "", "TC"]]

    def gs(self, calls, rows=ROWS):
        out = subprocess.run(["node", os.path.join(HERE, "approval_gs_harness.js")], text=True, capture_output=True, check=True,
                             input=json.dumps({"key": KEY, "rows": [], "materials": rows, "calls": calls}))
        return json.loads(out.stdout)

    def test_key_is_required(self):
        out = self.gs([{"action": a, "key": k, "ids": "a", "id": "a", "ng": "1"}
                       for a in ("materials", "thumbs", "material_ng") for k in ("", "wrong")])
        for r in out["results"]:
            self.assertEqual(r, {"ok": False, "error": "合言葉が違います"})
        self.assertEqual(out["materials"], self.ROWS)

    def test_list_and_thumbs(self):
        out = self.gs([{"action": "materials", "key": KEY}, {"action": "thumbs", "key": KEY, "ids": "c,a,zzz"},
                       {"action": "thumbs", "key": KEY, "ids": ",".join(["a"] * 41)}])["results"]
        self.assertEqual(out[0]["items"][0]["uses"], [["2027-01-07", "紹介"], ["2026-09-03", "美容"]])
        self.assertEqual([i["ng"] for i in out[0]["items"]], [False, True, False])
        self.assertNotIn("TA", json.dumps(out[0]))
        self.assertEqual(out[1]["thumbs"], {"a": "TA", "c": "TC"})
        self.assertFalse(out[2]["ok"])

    def test_ng_toggle(self):
        out = self.gs([{"action": "material_ng", "key": KEY, "id": "a", "ng": "1"},
                       {"action": "material_ng", "key": KEY, "id": "b", "ng": "0"},
                       {"action": "material_ng", "key": KEY, "id": "zzz", "ng": "1"},
                       {"action": "material_ng", "key": KEY, "id": "a", "ng": "=1"}])
        self.assertEqual([r["ok"] for r in out["results"]], [True, True, False, False])
        self.assertEqual([r[6] for r in out["materials"]], ["NG", "", ""])

    def test_no_ledger_yet(self):
        self.assertIn("まだありません", self.gs([{"action": "materials", "key": KEY}], rows=None)["results"][0]["error"])

    def test_page_filter(self):
        js = os.path.join(HERE, "..", "docs", "posts", "materials.js")
        code = ("const M=require(process.argv[1]);const i=[{name:'\\u30c8\\u3099\\u30ec\\u30b9.JPG',folder:'menu',uses:[],length:''},"
                "{name:'b',folder:'menu',uses:[1],length:'同名あり'},{name:'c',folder:'video',uses:[],ng:true,length:'0:12'}];"
                "const n=a=>a.map(x=>i.indexOf(x));process.stdout.write(JSON.stringify([n(M.filter(i,'','','ドレス')),"
                "n(M.filter(i,'','new','')),n(M.filter(i,'','ng','')),n(M.filter(i,'menu','used','')),i.map(x=>!!M.whyNot(x))]))")
        out = subprocess.run(["node", "-e", code, os.path.abspath(js)], text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(out.stdout), [[0], [0], [2], [1], [False, True, True]])
        with open(js, encoding="utf-8") as fh:
            self.assertNotIn("innerHTML", fh.read())


if __name__ == "__main__":
    unittest.main()
