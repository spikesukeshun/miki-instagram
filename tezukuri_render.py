"""手づくりデザイン（post_style: "tezukuri"）の描画。

2026-12 のデザイン全面刷新で、ご本人が選んだ3つの型を描く。
  pen    … 案10「写真に直接ペン書き」（メイン・週2回）
  dayori … 案3「わら半紙の学級だより」（おふざけ回）
  memo   … 案4「からだメモ（記入用紙）」（おふざけ回）

案A・案B（generate_carousel.py の Pillow 描画）とは別に、HTML テンプレート
（templates/tezukuri.html.j2）を headless Chrome で撮影して作る。手書きの揺れ・
紙の質感・縦書きを Pillow で再現すると、試作で選ばれた見た目から離れるため。

はみ出しの扱い:
  文字の枠はテンプレート側で固定してあり、入りきらない時は枠ごとに文字を小さくする
  （最小で既定の FIT_MIN_SCALE 倍まで）。それでも入らなければ ValueError で止める。
  画像の外に文字が切れたまま投稿が完成する経路は作らない。
フォント:
  fonts/tezukuri/ に同梱（Google Fonts・OFL）。ネットから読み込まないので、
  回線の状態で見た目が変わらない。読み込めなかった時も止める。
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from PIL import Image

W, H = 1080, 1350
HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(HERE, "templates")
FONT_DIR = os.path.join(HERE, "fonts", "tezukuri")
# 使う Chrome。環境変数 TEZUKURI_CHROME（GitHub Actions はこれ）→ 画面なし専用の Chrome
# （Google の Chrome for Testing の chrome-headless-shell）→ ふだんの Chrome の順。
# ふだんの Chrome を画面なしで動かしても、Mac の Dock の「最近使ったアプリ」に
# Chrome が増えていく（2026-12-21 に指摘）。画面なし専用の版はアプリ扱いされないので出ない。
# 入れ方: rules/carousel-design.md の「手づくりデザイン」
HEADLESS_SHELL = os.path.expanduser(
    "~/Library/Application Support/miki-instagram/"
    "chrome-headless-shell-mac-x64/chrome-headless-shell")
CHROME = os.environ.get("TEZUKURI_CHROME") or (
    HEADLESS_SHELL if os.path.exists(HEADLESS_SHELL)
    else "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

# 文字を縮めてよい下限（テンプレートの既定サイズに対する倍率）。
# これより小さくしないと入らない文章は、スマホで読めないので止める。
FIT_MIN_SCALE = 0.72

FONT_FILES = {
    "Yusei Magic": "YuseiMagic-Regular.ttf",
    "Yuji Boku": "YujiBoku-Regular.ttf",
    "Klee One": "KleeOne-SemiBold.ttf",
    "Zen Kurenaido": "ZenKurenaido-Regular.ttf",
    "Zen Maru Gothic": "ZenMaruGothic-Bold.ttf",
    "BIZ UDMincho": "BIZUDMincho-Regular.ttf",
}

# デザインごとの型。CTA は type="cta" のまま layout でデザインを指定する
# （CTA固定文言チェック・check_lp_guidance() が type=="cta" を見ているため）。
from review_post import TEZUKURI_DESIGN_TYPES as DESIGN_TYPES  # 型の一覧の正
TEZUKURI_TYPES = set().union(*DESIGN_TYPES.values())
TEZUKURI_CTA_LAYOUTS = set(DESIGN_TYPES)
COVER_VARIANTS = {"dayori_cover": {"gogai", "manga", "test"},
                  "memo_cover": {"monshin", "report", "receipt"}}
PEN_MARKS = {"none", "circle", "ox"}
MANGA_FACES = {"determined", "sleep", "surprise", "smile"}
VOICE_ICONS = {"shoe", "elevator", "leg", "phone", "pillow", "cup", "clock", "bag"}
TEST_MARKS = {"circle", "hanamaru"}

# 個数の上限（枠の数がテンプレートで決まっている）
LIMITS = {
    ("pen_notes", "notes"): 4, ("pen_paper", "items"): 4,
    ("dayori_voices", "voices"): 3, ("dayori_manga", "panels"): 4,
    ("dayori_test", "questions"): 3, ("memo_check", "items"): 5,
    ("memo_report", "rows"): 4, ("memo_receipt", "lines"): 6,
    ("memo_cover", "options"): 2,
}


def design_of(slide: dict) -> str | None:
    """スライドがどのデザインに属するか（tezukuri の型でなければ None）。"""
    t = slide.get("type")
    if t == "cta":
        lay = slide.get("layout")
        return lay if lay in TEZUKURI_CTA_LAYOUTS else None
    for d, types in DESIGN_TYPES.items():
        if t in types:
            return d
    return None


def _req(slide, key, where):
    v = slide.get(key)
    if v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, (list, dict)) and not v):
        raise ValueError(f"{where}: {slide.get('type')} 型には \"{key}\" が必要です")
    return v


def validate_slide(slide: dict, where: str = "スライド") -> None:
    """背景を落とす前に、型ごとの必須項目・選択肢・個数を確かめる（描画時の失敗を前倒し）。"""
    t = slide.get("type")
    if t == "cta":
        return
    if t not in TEZUKURI_TYPES:
        raise ValueError(f"{where}: type=\"{t}\" は手づくりデザインの型ではありません")
    for (typ, key), n in LIMITS.items():
        if t == typ and len(slide.get(key) or []) > n:
            raise ValueError(f"{where}: {key} は{n}個までです（{len(slide[key])}個）")
    if t in COVER_VARIANTS:
        v = _req(slide, "variant", where)
        if v not in COVER_VARIANTS[t]:
            raise ValueError(f"{where}: variant=\"{v}\" は不正です（{' / '.join(sorted(COVER_VARIANTS[t]))}）")
    if t == "pen_cover":
        _req(slide, "title", where)
        mark = slide.get("mark", "none")
        if mark not in PEN_MARKS:
            raise ValueError(f"{where}: mark=\"{mark}\" は不正です（{' / '.join(sorted(PEN_MARKS))}）")
        if mark == "circle":
            box = _req(slide, "mark_box", where)
            if not (isinstance(box, list) and len(box) == 4):
                raise ValueError(f"{where}: mark_box は [x, y, 幅, 高さ]（px）で書いてください")
    elif t == "pen_notes":
        _req(slide, "title", where)
        for j, n in enumerate(_req(slide, "notes", where), 1):
            if not n.get("text") or not isinstance(n.get("at"), list) or len(n["at"]) != 2:
                raise ValueError(f"{where} notes[{j}]: text と at:[x, y] が必要です")
            arrow = n.get("arrow")
            if arrow is not None and not (isinstance(arrow, list) and len(arrow) == 4):
                raise ValueError(f"{where} notes[{j}]: arrow は [x1, y1, x2, y2] で書いてください")
    elif t == "pen_paper":
        _req(slide, "title", where)
    elif t == "pen_vertical":
        _req(slide, "text", where)
    elif t == "pen_versus":
        for side in ("bad", "good"):
            s = _req(slide, side, where)
            if not s.get("title") or not s.get("text"):
                raise ValueError(f"{where}: {side} には title と text が必要です")
    elif t in ("pen_text", "dayori_text", "memo_text"):
        _req(slide, "title", where)
        _req(slide, "text", where)
    elif t == "dayori_voices":
        _req(slide, "title", where)
        for j, v in enumerate(_req(slide, "voices", where), 1):
            if not v.get("who") or not v.get("say"):
                raise ValueError(f"{where} voices[{j}]: who と say が必要です")
            if v.get("icon", "shoe") not in VOICE_ICONS:
                raise ValueError(f"{where} voices[{j}]: icon は {' / '.join(sorted(VOICE_ICONS))} のどれか")
    elif t == "dayori_manga":
        panels = _req(slide, "panels", where)
        if len(panels) != 4:
            raise ValueError(f"{where}: panels はちょうど4コマです（{len(panels)}）")
        for j, p in enumerate(panels, 1):
            if not p.get("text"):
                raise ValueError(f"{where} panels[{j}]: text が必要です")
            if p.get("face", "smile") not in MANGA_FACES:
                raise ValueError(f"{where} panels[{j}]: face は {' / '.join(sorted(MANGA_FACES))} のどれか")
    elif t == "dayori_test":
        for j, q in enumerate(_req(slide, "questions", where), 1):
            if not q.get("q") or not q.get("a"):
                raise ValueError(f"{where} questions[{j}]: q と a が必要です")
            if q.get("mark", "circle") not in TEST_MARKS:
                raise ValueError(f"{where} questions[{j}]: mark は circle / hanamaru")
    elif t == "memo_check":
        _req(slide, "title", where)
        _req(slide, "items", where)
    elif t == "memo_report":
        for j, r in enumerate(_req(slide, "rows", where), 1):
            if not r.get("subject") or not str(r.get("grade", "")).strip():
                raise ValueError(f"{where} rows[{j}]: subject と grade が必要です")
    elif t == "memo_receipt":
        for j, r in enumerate(_req(slide, "lines", where), 1):
            if not r.get("name") or not r.get("value"):
                raise ValueError(f"{where} lines[{j}]: name と value が必要です")
    if t in ("dayori_cover", "memo_cover"):
        _req(slide, "title", where)


def validate_post(slides: list) -> str:
    """1投稿の中でデザインが1つにそろっているかを確かめ、そのデザイン名を返す。"""
    designs = {design_of(s) for s in slides}
    if None in designs:
        bad = [i + 1 for i, s in enumerate(slides) if design_of(s) is None]
        raise ValueError(
            f"post_style=\"tezukuri\" に手づくりデザイン以外の型があります（スライド{bad}）。\n"
            f"  CTA は \"layout\" に pen / dayori / memo のどれかを書いてください。")
    if len(designs) != 1:
        raise ValueError(f"1つの投稿に複数のデザインが混ざっています: {sorted(designs)}")
    for i, s in enumerate(slides, 1):
        validate_slide(s, f"スライド{i}")
    return designs.pop()


# ---------------------------------------------------------------------------
# 描画
# ---------------------------------------------------------------------------
def _arrow_path(x1, y1, x2, y2):
    """手で引いたような、少し曲がった矢印（線＋やじり）の SVG path。"""
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    dx, dy = x2 - x1, y2 - y1
    cx, cy = mx - dy * 0.18, my + dx * 0.18
    # やじりは終点での向き（制御点→終点）から作る
    vx, vy = x2 - cx, y2 - cy
    ln = max((vx * vx + vy * vy) ** 0.5, 1)
    ux, uy = vx / ln, vy / ln
    size = 34
    lx, ly = x2 - ux * size - uy * size * 0.7, y2 - uy * size + ux * size * 0.7
    rx, ry = x2 - ux * size + uy * size * 0.7, y2 - uy * size - ux * size * 0.7
    return (f"M{x1:.0f} {y1:.0f}Q{cx:.0f} {cy:.0f} {x2:.0f} {y2:.0f}"
            f"M{lx:.0f} {ly:.0f}L{x2:.0f} {y2:.0f}L{rx:.0f} {ry:.0f}")


def _hl(text: str, highlight: str | None) -> str:
    """改行と強調（highlight の文字列を黄色にする）を入れた HTML を返す。"""
    s = html.escape(text or "")
    if highlight:
        h = html.escape(highlight)
        if h not in s:
            raise ValueError(f"highlight「{highlight}」が本文にありません")
        s = s.replace(h, f'<span class="ye">{h}</span>', 1)
    return s


def _env():
    env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=True,
                      undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True)
    env.globals.update(arrow=_arrow_path, hl=_hl)
    return env


def _font_css() -> str:
    rules = []
    for fam, fn in FONT_FILES.items():
        path = os.path.join(FONT_DIR, fn)
        if not os.path.exists(path):
            raise FileNotFoundError(f"フォントがありません: {path}")
        rules.append(f"@font-face{{font-family:'{fam}';src:url('file://{path}');font-display:block}}")
    return "\n".join(rules)


def _run_chrome(args, timeout=90):
    if not os.path.exists(CHROME):
        raise FileNotFoundError(f"Google Chrome が見つかりません: {CHROME}")
    return subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-first-run",
                           "--hide-scrollbars", "--allow-file-access-from-files",
                           f"--window-size={W},{H}", "--virtual-time-budget=15000", *args],
                          capture_output=True, text=True, timeout=timeout)


def render_slide(img: Image.Image, slide: dict, index: int = 1, cta_text: dict = None) -> Image.Image:
    """1枚を描いて PIL 画像で返す（generate_carousel.generate_with_slides から呼ばれる）。"""
    t = slide.get("type")
    validate_slide(slide, f"スライド{index}")
    design = design_of(slide)
    with tempfile.TemporaryDirectory(prefix="tezukuri_") as tmp:
        img.convert("RGB").save(os.path.join(tmp, "bg.jpg"), "JPEG", quality=95)
        page = _env().get_template("tezukuri.html.j2").render(
            s=slide, t=t, design=design, font_css=_font_css(), cta=cta_text or {},
            focus=f"{float(slide.get('focus_y', 0.5)) * 100:.0f}%",
            fx=f"{float(slide.get('focus_x', 0.5)) * 100:.0f}%",
            fit_min=FIT_MIN_SCALE, seed=7 + index)
        page_path = os.path.join(tmp, "slide.html")
        with open(page_path, "w", encoding="utf-8") as f:
            f.write(page)
        prof = os.path.join(tmp, "prof")
        url = "file://" + page_path
        dom = _run_chrome([f"--user-data-dir={prof}", "--dump-dom", url])
        m = re.search(r"<title>(.*?)</title>", dom.stdout or "", re.S)
        status = html.unescape(m.group(1)) if m else ""
        if status != "OK":
            raise ValueError(
                f"スライド{index}（{t}）を描けませんでした: {status or '（Chrome の応答なし）'}\n"
                f"  文字が枠に入らない場合は、文章を短くするか改行の位置を変えてください。")
        sm = re.search(r'data-scales="([^"]*)"', dom.stdout or "")
        scales = [float(x) for x in sm.group(1).split(",") if x] if sm else []
        if scales and min(scales) < 0.86:
            print(f"    ⚠ スライド{index}（{t}）: 文字を{min(scales):.0%}まで縮めました。"
                  f"小さすぎないか画像で確かめてください")
        png = os.path.join(tmp, "out.png")
        _run_chrome([f"--user-data-dir={prof}", f"--screenshot={png}", url])
        if not os.path.exists(png):
            raise RuntimeError(f"スライド{index}: Chrome が画像を書き出しませんでした")
        out = Image.open(png).convert("RGB")
        out.load()
        shutil.rmtree(prof, ignore_errors=True)
    if out.size != (W, H):
        raise RuntimeError(f"スライド{index}: 画像の大きさが {out.size} です（{W}x{H} のはず）")
    return out
