"""一覧ページの「修正を頼む」（docs/posts/revise.js）のテスト。ネットワークには出ない。"""
import glob
import json
import os
import re
import shutil
import subprocess
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
JS = os.path.join(ROOT, "docs", "posts", "revise.js")


@unittest.skipUnless(shutil.which("node"), "node が無い")
class ReviseTest(unittest.TestCase):
    def js(self, body, data=None):
        code = ("const R=require(process.argv[1]);const D=JSON.parse(require('fs').readFileSync(0,'utf8'));"
                "process.stdout.write(JSON.stringify((()=>{" + body + "})()))")
        out = subprocess.run(["node", "-e", code, os.path.abspath(JS)], input=json.dumps(data), text=True,
                             capture_output=True, check=True)
        return json.loads(out.stdout)

    def test_compose(self):
        text = self.js("""
            const post={slides:[[{text:'表紙'}],[{text:'ここで\\nお話'},{text:'消す文'},{text:'そのまま'}]],caption:[{text:'一行目'},{text:'二行目'}]};
            const d=R.newDraft(),s=d.slides[1]=R.newSlide();d.slides[0]=R.newSlide();
            s.edits={0:{kind:'chg',text:'新しい\\n文'},1:{kind:'del',text:''},2:{kind:'chg',text:'そのまま'}};
            s.photo='mat';s.mat={name:'Droom.JPG',folder:'施術・メニュー紹介'};s.move='少し下げる';
            d.caption={0:{kind:'add',text:'足す文'},1:{kind:'add',text:' '}};
            d.cut={'#a':true};d.add={'#b':true};d.addText='c、＃d #b';d.memo=' ひとこと ';
            return R.compose(post,d)""")
        self.assertEqual(text, "【2枚目】\n・「ここで\nお話」を「新しい\n文」に変更\n・「消す文」を削除\n"
                               "・写真を「Droom.JPG」（施術・メニュー紹介のフォルダ）に変更\n・写真を0.1下げる（上の方をもっと見せる）\n"
                               "【キャプション】\n・「一行目」の下に「足す文」を足す\n"
                               "【ハッシュタグ】\n・削除：#a\n・追加：#b #c #d\n【補足】\nひとこと")

    def test_nothing_selected_is_empty(self):
        self.assertEqual(self.js("""const d=R.newDraft();d.slides[0]=R.newSlide();
            return R.compose({slides:null,caption:[]},d)"""), "")

    def test_fixed_words_cannot_be_selected(self):
        r = self.js("""return [R.slideTexts({type:'cta',title:'固定',subtitle:'固定2',body:'本文',layout:'pen'}),
            R.captionLines('導入\\n\\nMIKIです。\\nMIKI指名 Instagram限定20%OFF（VIPコースのみ）\\n※ギフトチケット・ペアコースは対象外です')]""")
        self.assertEqual([(t["text"], t["fixed"]) for t in r[0]], [("固定", True), ("固定2", True), ("本文", False)])
        self.assertEqual([t["fixed"] for t in r[1]], [False, True, True, True])

    def test_real_contents_show_only_words(self):
        files = sorted(glob.glob(os.path.join(ROOT, "content_202[6-9]-*.json")))
        self.assertTrue(files)
        for f in files:
            with open(f, encoding="utf-8") as fh:
                slides = json.load(fh)["slides"]
            for i, texts in enumerate(self.js("return D.map(R.slideTexts)", slides), 1):
                self.assertTrue(texts, f"{f} {i}枚目の文が無い")
                for t in texts:
                    self.assertIsNone(re.search(r"\.(jpe?g|png|heic|webp)$|^[a-z_]+$", t["text"], re.I),
                                      f"{f} {i}枚目に文ではない項目: {t['text']}")

    def test_limit_matches_receiver(self):
        with open(os.path.join(ROOT, "apps_script", "approval.gs"), encoding="utf-8") as f:
            limit = int(re.search(r"REVISE_MAX = (\d+)", f.read()).group(1))
        self.assertEqual(self.js("return R.MAX"), limit)

    def test_never_reads_text_as_html(self):
        with open(JS, encoding="utf-8") as f:
            self.assertNotIn("innerHTML", f.read())


if __name__ == "__main__":
    unittest.main()
