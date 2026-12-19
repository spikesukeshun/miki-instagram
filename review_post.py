"""
投稿内容の校閲スクリプト。
content.json を読み込み、CLAUDE.md の11項目チェックリストを自動検証する。

Usage:
    python review_post.py [content.json のパス] [--revision "修正依頼文"]
"""

import os
import sys
import json
import re
import argparse
import difflib
import unicodedata

EMOJI_PATTERN = re.compile(
    "[\U0001F300-\U0001F9FF"
    "\U00002600-\U000027BF"
    "\U0001FA00-\U0001FA9F"
    "\U0001FA70-\U0001FAFF"
    "\U00002702-\U000027B0]+",
    flags=re.UNICODE,
)

CTA_REQUIRED_TITLE = "MIKI指名 Instagram限定20%OFF（VIPコースのみ）"
CTA_REQUIRED_TITLE_ALT = "MIKI指名 Instagram限定20%OFF\n（VIPコースのみ）"

# 20%OFF の対象外（恒久ルール・2026-10-30）。ギフトチケットとペアコースには
# MIKI指名の20%OFF を適用できない（ギフトチケットの問い合わせが初めて DM に来た日に
# ユーザーから指示）。CTAスライドには generate_carousel.py がタイトルの直下へ
# 自動で描くので content.json には書かない。キャプションは CTA 行の次の行に置く。
CTA_DISCOUNT_EXCLUSION = "※ギフトチケット・ペアコースは対象外です"
CAPTION_CTA_LINE = "MIKI指名 Instagram限定20%OFF（VIPコースのみ）"

# CTAスライドの subtitle も固定文言（恒久ルール・2026-09-06）。
# コースの流れと料金が LP にまとまっていることを、毎回同じ言葉で伝える。
# 💌 は generate_carousel.py が描画時に最終行へ足すので、ここには書かない。
CTA_REQUIRED_SUBTITLE = (
    "コースの流れとご料金は\n"
    "プロフィールのリンクにまとめています\n"
    "気になる方はのぞいてみてください"
)


def normalize_cta_subtitle(subtitle: str) -> str:
    """固定文言との比較用に正規化する。

    - NFC に揃える。描画側（generate_carousel.normalize_text）が NFC 正規化して
      から描くので、校閲だけ素通しだと「画像は正しいのに校閲が落ちる」ズレが出る
    - 行末の空白と、書かれていた場合の 💌 を落とす（💌 は描画時の自動付与が正）。
      異体字セレクタ U+FE0F 付きの「💌️」でコピーされることがあるので一緒に外す
    """
    text = unicodedata.normalize("NFC", str(subtitle))
    lines = [re.sub(r"[\s\U0001F48C\uFE0F]+$", "", line) for line in text.split("\n")]
    return "\n".join(lines).strip()


def count_emojis(text: str) -> int:
    return sum(len(m) for m in EMOJI_PATTERN.findall(text))


def check_caption_seo_intro(caption: str) -> tuple[bool, str]:
    """キャプション1〜2行目にSEO導入文があり、MIKIです。が3行目以降か確認"""
    lines = caption.split("\n")
    first_nonempty = next((l for l in lines if l.strip()), "")
    if first_nonempty.strip() == "MIKIです。":
        return False, "キャプション1行目が「MIKIです。」— 主要キーワードを含む導入文を先に書いてください"
    miki_start_idx = next(
        (i for i, l in enumerate(lines) if l.strip() == "MIKIです。"), None
    )
    if miki_start_idx is None:
        return False, "キャプションに「MIKIです。」が見つかりません"
    if miki_start_idx < 2:
        return False, f"「MIKIです。」が{miki_start_idx + 1}行目— 3行目以降に移動してください"
    return True, f"「MIKIです。」は{miki_start_idx + 1}行目から ✓"


def check_caption_emoji_count(caption: str) -> tuple[bool, str]:
    count = count_emojis(caption)
    if count < 3:
        return False, f"絵文字が少なすぎます（{count}個）— 3〜5個が目安"
    if count > 5:
        return False, f"絵文字が多すぎます（{count}個）— 3〜5個が目安"
    return True, f"絵文字数: {count}個 ✓"


def check_caption_forbidden_chars(caption: str) -> tuple[bool, str]:
    if "——" in caption:
        return False, "キャプションに「——」（em dash）が含まれています— 使用禁止"
    return True, "禁止文字なし ✓"


def check_caption_has_cta(caption: str) -> tuple[bool, str]:
    if CAPTION_CTA_LINE not in caption:
        return False, f"キャプション末尾にCTA「{CAPTION_CTA_LINE}」がありません"
    # 注記が離れた段落にあると、どの割引の話か分からなくなるので CTA 行の直後に限る。
    # 文字列の部分一致だと、注記の行に別の文が続いていても通ってしまうので行単位で見る
    lines = [line.strip() for line in caption.splitlines()]
    if not any(CAPTION_CTA_LINE in line and nxt == CTA_DISCOUNT_EXCLUSION
               for line, nxt in zip(lines, lines[1:])):
        return False, (f"キャプションのCTA行の次の行に、20%OFFの対象外の注記がありません\n"
                       f"  CTA行の直後に「{CTA_DISCOUNT_EXCLUSION}」を入れてください")
    return True, "キャプションCTA（対象外の注記つき）✓"


# 20%OFF への言及を探す時の書き方の揺れ（NFKC で ％・全角数字・全角英字は半角になる。
# 「20% OFF」のように間に空白が入る書き方も拾う）
DISCOUNT_MENTION_RE = re.compile(r"20\s*%\s*(OFF|オフ)", re.IGNORECASE)
# 文字として描かれないフィールド。ここの値に 20%OFF が入っていても読者には見えない
NON_DISPLAY_SLIDE_KEYS = {"filename", "bg_strategy", "bg_prompt", "bg_generate_reason",
                          "reuse_source", "reuse_theme", "reuse_filename", "local_path",
                          "focus_y_reason", "seed", "bubble"}


def _displayed_strings(value) -> list[str]:
    """スライドの値から文字列を再帰的に集める（price の columns / highlight も含む）。"""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for k, v in value.items() if k not in NON_DISPLAY_SLIDE_KEYS
                for s in _displayed_strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _displayed_strings(v)]
    return []


def check_discount_exclusion_on_slides(slides: list) -> list[tuple[bool, str]]:
    """CTA以外のスライドで 20%OFF に触れたら、同じスライドに対象外の注記を書かせる。

    料金スライドやコース紹介で割引後の価格を見せると、ギフトチケット・ペアコースでも
    その価格になると読めてしまう。CTAスライドは描画側で自動で添えるので対象外。
    """
    results = []
    exclusion = unicodedata.normalize("NFKC", CTA_DISCOUNT_EXCLUSION)
    for i, slide in enumerate(slides, 1):
        # cta は描画側が注記を添える。raw は末尾固定2枚の画像をそのまま貼る型で、
        # フィールドの文字を一切描かない（generate_raw）ので、見えない値で止めない
        if slide.get("type") in ("cta", "raw"):
            continue
        shown = unicodedata.normalize("NFKC", "\n".join(_displayed_strings(slide)))
        if not DISCOUNT_MENTION_RE.search(shown):
            continue
        if exclusion in shown:
            results.append((True, f"スライド{i}: 20%OFFの対象外の注記あり ✓"))
        else:
            results.append(
                (False, f"スライド{i}: 20%OFF に触れているのに、対象外の注記がありません\n"
                        f"  同じスライドの notes / footer / text に「{CTA_DISCOUNT_EXCLUSION}」を入れてください")
            )
    return results


# 年代括りの定型導入（例: 「30代・40代の女性へ」）
GENERIC_OPENER_RE = re.compile(r"^[2-5]0代\s*[・,、,]?\s*[2-5]0代")


def _normalize_prefix(text: str, n: int = 12) -> str:
    return re.sub(r"\s", "", text)[:n]


def check_caption_seo_opener(caption: str, recent_path: str = "recent_insights.json") -> tuple[bool, str]:
    """導入文（1行目）が定型化・直近投稿と重複していないか確認。
    recent_insights.json があれば直近投稿の導入文と照合する（posts[].intro 必須）。"""
    intro = next((l.strip() for l in caption.split("\n") if l.strip()), "")
    if not intro:
        return True, "導入文チェック（導入なし・スキップ）"

    # 1) 直近投稿と同一の定型導入か
    if os.path.exists(recent_path):
        try:
            with open(recent_path, encoding="utf-8") as f:
                data = json.load(f)
            recent_intros = [p.get("intro", "") for p in data.get("posts", []) if p.get("intro")]
        except (json.JSONDecodeError, OSError):
            recent_intros = []
        new_pref = _normalize_prefix(intro)
        if any(_normalize_prefix(s) == new_pref for s in recent_intros):
            return False, f"導入文が直近投稿と同じ定型です（「{new_pref}…」）— 投稿ごとに固有の一文で開始してください"

    # 2) 年代括りの汎用テンプレ（recent が無い場合の保険）
    if GENERIC_OPENER_RE.match(intro):
        return False, f"導入文が定型の年代括りです（「{intro[:14]}…」）— 没個性化回避のため固有の切り口に変更してください"

    return True, "導入文の独自性 ✓"


# Drive のテーマフォルダキー。reward は現在0枚なので使用不可。
VALID_REUSE_THEMES = {"menu", "bridal", "lifestyle"}
EMPTY_REUSE_THEMES = {"reward"}

# 投稿スタイル。content.json のトップレベル post_style に書く。省略時は standard。
# create_post.py もここを import する（同じ一覧を2か所に持たない）。
VALID_POST_STYLES = {"standard", "flipbook", "phrase", "mosaic", "tezukuri"}
# post_style 別の、content.json に書けるスライド枚数の上限。
# Instagram の Graph API はカルーセル10枚が上限（アプリは20枚だがAPIは10枚）。
# standard は末尾固定2枚が自動で付くので 6+2=8 枚、flipbook / phrase は
# 固定2枚を付けない代わりに本体でその枠を使う。
# tezukuri は末尾固定2枚（案Aの画像）を付けない代わりに、自前のCTAまで含めて8枚（standard の6+2と同じ）。
POST_STYLE_MAX_SLIDES = {"standard": 6, "flipbook": 10, "phrase": 9, "mosaic": 10, "tezukuri": 8}
# 末尾2枚（slide8 / slide7）を自動追加「しない」post_style。
# 「standard のときだけ追加する」ではなく「この集合のときだけ抑止する」と書くことで、
# 万一未知の値がすり抜けても既存挙動（固定2枚あり）に倒れる。
NO_FOOTER_POST_STYLES = {"flipbook", "phrase", "mosaic", "tezukuri"}
# post_style 別に、末尾のCTA以外のスライドで使ってよい型。
# post_style は "flipbook" なのに中身が phrase 型、のような食い違い
# （宣言と実体の二重の真実）を防ぐ。standard は従来どおり制限しない。
POST_STYLE_BODY_TYPES = {
    "flipbook": {"frame"},
    "phrase": {"phrase", "frame"},   # 導入に文字なしの1枚を置けるよう frame も許す
    "mosaic": {"tile"},
    "tezukuri": {"pen_cover", "pen_notes", "pen_paper", "pen_vertical", "pen_versus", "pen_text",
                 "dayori_cover", "dayori_voices", "dayori_manga", "dayori_test", "dayori_text",
                 "memo_cover", "memo_check", "memo_report", "memo_receipt", "memo_text"},
}
# 手づくりデザイン（post_style: "tezukuri"・2026-12〜）のデザインごとの型。
# 1つの投稿は1つのデザインにそろえ、最後の CTA は "layout" にデザイン名を書く。
# 描画は tezukuri_render.py（HTML を Chrome で撮影）。ここは jinja2 を使わない
# 場所（GitHub Actions からも読まれる）なので、型の一覧だけをここに置く。
TEZUKURI_DESIGN_TYPES = {
    "pen": {"pen_cover", "pen_notes", "pen_paper", "pen_vertical", "pen_versus", "pen_text"},
    "dayori": {"dayori_cover", "dayori_voices", "dayori_manga", "dayori_test", "dayori_text"},
    "memo": {"memo_cover", "memo_check", "memo_report", "memo_receipt", "memo_text"},
}
assert set().union(*TEZUKURI_DESIGN_TYPES.values()) == POST_STYLE_BODY_TYPES["tezukuri"]
# cta の layout に書ける値（photo は案B、残りは手づくりデザイン）
VALID_CTA_LAYOUTS = {"photo", *TEZUKURI_DESIGN_TYPES}
# mosaic の区画数（3×3）。tile スライドはちょうどこの枚数にする。
# 足りないと9枚目で一文も写真もそろわず、多いと区画からあふれる。
# generate_carousel.py はここから格子の大きさを決める（同じ数を2か所に持たない）。
MOSAIC_TILE_COUNT = 9


def check_backgrounds(slides: list) -> list[tuple[bool, str]]:
    """背景画像の指定をチェックする。

    背景は Drive のサロン実写（reuse / edit）を基本とし、AI生成（generate）は
    使わない。どうしても generate が必要なときだけ、そのスライドに
    "bg_generate_reason" で理由を書いて明示的にオプトインする。
    理由なしの generate を通してしまうと、Drive を見に行かないまま
    全スライドがAI画像の投稿が自動で出来上がる（2026-08-13分で実際に発生）。
    """
    results = []
    for i, slide in enumerate(slides, 1):
        strategy = slide.get("bg_strategy")

        if not strategy:
            results.append((False, f"スライド{i}: bg_strategy が指定されていません（reuse / edit / generate）"))
            continue

        if strategy == "generate":
            reason = str(slide.get("bg_generate_reason", "")).strip()
            if not reason:
                results.append(
                    (False, f"スライド{i}: bg_strategy=\"generate\"（AI生成）です— 背景はDriveのサロン実写を使ってください\n"
                            f"  Driveの候補を目視で確認してから reuse / edit を選ぶこと。\n"
                            f"  やむを得ずAI生成する場合のみ、そのスライドに \"bg_generate_reason\" で理由を明記してください")
                )
            else:
                results.append((True, f"スライド{i}: generate（理由明記あり: {reason[:40]}）✓"))
            continue

        if strategy in ("reuse", "edit"):
            missing = [k for k in ("reuse_source", "reuse_theme", "reuse_filename") if not slide.get(k)]
            if missing:
                results.append(
                    (False, f"スライド{i}: bg_strategy=\"{strategy}\" なのに {', '.join(missing)} がありません\n"
                            f"  reuse_source / reuse_theme / reuse_filename は3つセットで必須（省略するとAI生成に落ちます）")
                )
                continue
            if slide["reuse_source"] != "drive":
                results.append(
                    (False, f"スライド{i}: reuse_source=\"{slide['reuse_source']}\" — Drive写真を使う場合は \"drive\" を指定してください")
                )
                continue
            theme = slide["reuse_theme"]
            if theme in EMPTY_REUSE_THEMES:
                results.append((False, f"スライド{i}: reuse_theme=\"{theme}\" は現在0枚のため使用できません"))
                continue
            if theme not in VALID_REUSE_THEMES:
                results.append(
                    (False, f"スライド{i}: reuse_theme=\"{theme}\" は不正です（{' / '.join(sorted(VALID_REUSE_THEMES))}）")
                )
                continue
            results.append((True, f"スライド{i}: {strategy} ← drive/{theme}/{slide['reuse_filename']} ✓"))
            continue

        if strategy == "local":
            # 案B（flipbook）は全スライドが local になる。ここで何も出さないと
            # 背景について1行も出ない校閲レポートが普通になってしまう。
            local_path = slide.get("local_path", "")
            if not local_path:
                results.append((False, f"スライド{i}: bg_strategy=\"local\" なのに "
                                       f"local_path がありません"))
            elif not os.path.exists(local_path):
                results.append((False, f"スライド{i}: local_path=\"{local_path}\" が"
                                       f"見つかりません"))
            else:
                results.append((True, f"スライド{i}: local ← {local_path} ✓"))
            continue

        results.append((False, f"スライド{i}: bg_strategy=\"{strategy}\" は未知の値です"))

    return results


LP_PROFILE_WORD = "プロフィール"
LP_LINK_WORDS = ("リンク", "URL")


def check_lp_guidance(caption: str, slides: list) -> list[tuple[bool, str]]:
    """LP（予約導線ページ）への誘導を毎回入れる（恒久ルール・2026-08-30）。

    キャプションと CTAスライドの subtitle の両方に、
    「プロフィール」＋「リンク（または URL）」の誘導を書く。
    プロフィール欄のリンクが LP の入口なので、DM 案内だけだと
    ページを見てもらえないまま終わる。
    """
    results = []

    if LP_PROFILE_WORD in caption and any(w in caption for w in LP_LINK_WORDS):
        results.append((True, "キャプションのLP誘導（プロフィールのリンク）✓"))
    else:
        results.append(
            (False, "キャプションに LP誘導がありません。"
                    "「プロフィールのリンクから」などプロフィール欄のページへ促す一文を入れてください")
        )

    cta = next((x for x in slides if x.get("type") == "cta"), None)
    if cta is None:
        return results

    subtitle = str(cta.get("subtitle", ""))
    if LP_PROFILE_WORD in subtitle and any(w in subtitle for w in LP_LINK_WORDS):
        results.append((True, "CTAスライドのLP誘導（プロフィールのリンク）✓"))
    else:
        # 文言は CTA_REQUIRED_SUBTITLE で固定済み。ここで別の書き方を勧めると
        # 直した先で固定文言チェックに落ちる（助言が互いに矛盾する）ので案内を揃える
        results.append(
            (False, f"CTAスライドの subtitle に LP誘導がありません（現在: {subtitle!r}）。"
                    f"固定文言をそのまま使ってください:\n  「{CTA_REQUIRED_SUBTITLE}」")
        )

    return results


def check_image_positions(slides: list, content_path: str) -> list[tuple[bool, str]]:
    """過去に使った画像は、同じ位置（focus_y）で切り取る。

    同じ Drive 写真を毎回ちがう高さで切ると、フィード上で別の写真に見える。
    過去の content.json を集計し、同じ画像・同じスライド型で使われた
    focus_y のどれとも一致しない場合に ❌ を出す。
    意図的に別の位置にしたい時は、そのスライドに focus_y_reason を書く。
    """
    try:
        from image_positions import past_positions, recommended_focus_y
    except ImportError:
        return [(True, "画像位置チェック（image_positions.py なし・スキップ）")]

    directory = os.path.dirname(os.path.abspath(content_path)) or "."
    results = []

    for i, slide in enumerate(slides, 1):
        name = slide.get("reuse_filename")
        if not name or slide.get("bg_strategy") not in ("reuse", "edit"):
            continue

        stype = slide.get("type")
        rows = past_positions(name, stype, directory, exclude=content_path)
        if not rows:
            continue  # 初めて使う画像・この型では初めて

        past = {r["focus_y"] for r in rows}
        current = slide.get("focus_y")
        if current in past:
            if len(past) > 1:
                rec = recommended_focus_y(name, stype, directory, exclude=content_path)
                results.append(
                    (True, f"スライド{i}: {name[:28]} 過去の位置と一致（focus_y={current}）"
                           f"— ただし過去に複数あり（多数派 {rec}）")
                )
            else:
                results.append(
                    (True, f"スライド{i}: {name[:28]} 過去の位置と一致（focus_y={current}）✓")
                )
            continue

        if str(slide.get("focus_y_reason", "")).strip():
            results.append(
                (True, f"スライド{i}: {name[:28]} 過去と別位置（理由明記あり: "
                       f"{slide['focus_y_reason'][:30]}）✓")
            )
            continue

        rec = recommended_focus_y(name, stype, directory, exclude=content_path)
        where = ", ".join(f"{r['file']}#{r['slide']}(focus_y={r['focus_y']})" for r in rows[:3])
        results.append(
            (False, f"スライド{i}: {name[:34]} は過去に別の位置で使われています\n"
                    f"  今回: focus_y={current} / 過去: {where}\n"
                    f"  → focus_y={rec} に揃えてください"
                    f"（意図的に変える場合は focus_y_reason に理由を書く）")
        )

    return results


# generate_carousel.py の generators 辞書に登録されている型。
# ここに無い型を書くと generate_carousel.py が KeyError で落ちるまで気づけないので、
# 校閲の時点で止める（型名の typo は実行時エラーのメッセージが原因を指さない）。
VALID_SLIDE_TYPES = {"cover", "text", "list", "price", "cta", "raw",
                     "frame", "phrase", "tile",
                     "pen_cover", "pen_notes", "pen_paper", "pen_vertical", "pen_versus", "pen_text",
                     "dayori_cover", "dayori_voices", "dayori_manga", "dayori_test", "dayori_text",
                     "memo_cover", "memo_check", "memo_report", "memo_receipt", "memo_text"}
# 手づくりデザインで、見出しとして MIKI を書いてよいフィールド（それ以外は本文扱い）
TEZUKURI_TITLE_KEYS = {"title", "type", "variant", "mark", "mark_box", "layout", "size",
                       "highlight", "checked", "circle", "red", "face", "icon", "at", "arrow",
                       "paper_top", "dim", "show_photo", "focus_x", "focus_y",
                       # 画面に出ない背景の指定（写真名に「MIKI」が入るものがあり、本文と誤認しないよう外す）
                       "bg_strategy", "bg_prompt", "bg_generate_reason", "reuse_source",
                       "reuse_theme", "reuse_filename", "filename", "seed", "focus_y_reason",
                       "smoke_alpha"}
# 本文として一人称・MIKI表記を見るフィールド。
# phrase 型には title が無く phrase が実質の本文なので、ここに入れないと
# 「本文の一人称は私」「本文にMIKIを書かない」が新形式で効かない。
BODY_TEXT_KEYS = ["text", "body", "phrase", "note"]


def check_slides(slides: list, post_style: str = "standard") -> list[tuple[bool, str]]:
    results = []

    for i, slide in enumerate(slides, 1):
        stype = slide.get("type", "")
        title = slide.get("title", "")
        body_keys = BODY_TEXT_KEYS
        body = " ".join(str(slide.get(k, "")) for k in body_keys)
        if post_style == "tezukuri" and stype != "cta":
            # 手づくりデザインは本文が notes / items / voices / panels などに散らばる。
            # 見出し以外に表示される文字を全部まとめて「本文」として見る。
            body = " ".join(_displayed_strings(
                {k: v for k, v in slide.items() if k not in TEZUKURI_TITLE_KEYS}))
        items = slide.get("items", [])
        bg_prompt = slide.get("bg_prompt", "")

        layout = slide.get("layout")
        if layout is not None:
            if stype != "cta":
                results.append((False, f"スライド{i}: layout は cta 型だけに書けます"))
            elif layout not in VALID_CTA_LAYOUTS:
                results.append((False, f"スライド{i}: layout=\"{layout}\" は不正です"
                                       f"（{' / '.join(sorted(VALID_CTA_LAYOUTS))}・省略で案A）"))
            elif layout in TEZUKURI_DESIGN_TYPES and post_style != "tezukuri":
                results.append((False, f"スライド{i}: layout=\"{layout}\" は post_style=\"tezukuri\" の投稿でだけ使えます"))

        if stype not in VALID_SLIDE_TYPES:
            results.append((False,
                            f"スライド{i}: type=\"{stype}\" は未知の型です"
                            f"（{' / '.join(sorted(VALID_SLIDE_TYPES))}）"))

        # 1. bg_prompt に no people
        if bg_prompt and "no people" not in bg_prompt:
            results.append((False, f"スライド{i}: bg_prompt に 'no people' がありません"))
        elif bg_prompt:
            results.append((True, f"スライド{i}: bg_prompt ✓"))

        # 2. スライド本文にMIKIが使われていないか
        # CTAスライドは「MIKIにお任せください♪」のようなブランドCTAフレーズを許可
        if stype != "cta" and "MIKI" in body:
            results.append((False, f"スライド{i}: 本文（text/body）に「MIKI」が含まれています— 「私」に変更してください"))
        if items and any("MIKI" in item for item in items):
            results.append((False, f"スライド{i}: list items に「MIKI」が含まれています"))

        # 3. listスライドのitemsが全角20文字以内か
        if stype == "list" and items:
            for j, item in enumerate(items, 1):
                if len(item) > 20:
                    results.append((False, f"スライド{i} 項目{j}: {len(item)}文字（全角20文字超え）— 折り返しなし固定幅のため要短縮"))

        # 4. CTAスライドのタイトル恒久ルール + body禁止フレーズ
        if stype == "cta":
            if title not in (CTA_REQUIRED_TITLE, CTA_REQUIRED_TITLE_ALT):
                results.append(
                    (False, f"スライド{i}（CTA）: タイトルが違います\n"
                            f"  現在: 「{title}」\n"
                            f"  必須: 「{CTA_REQUIRED_TITLE}」")
                )
            else:
                results.append((True, f"スライド{i}（CTA）タイトル ✓"))

            # CTAスライドの subtitle 固定文言チェック（恒久ルール・2026-09-06）
            raw_subtitle = slide.get("subtitle")
            if not isinstance(raw_subtitle, str) or not raw_subtitle.strip():
                results.append(
                    (False, f"スライド{i}（CTA）: subtitle がありません\n"
                            f"  必須: 「{CTA_REQUIRED_SUBTITLE}」")
                )
            elif normalize_cta_subtitle(raw_subtitle) != CTA_REQUIRED_SUBTITLE:
                results.append(
                    (False, f"スライド{i}（CTA）: subtitle が固定文言と違います\n"
                            f"  現在: 「{raw_subtitle}」\n"
                            f"  必須: 「{CTA_REQUIRED_SUBTITLE}」")
                )
            else:
                results.append((True, f"スライド{i}（CTA）subtitle 固定文言 ✓"))

            # CTAスライドbodyの禁止フレーズチェック
            CTA_BANNED_PHRASES = [
                "MIKIに会いに来てください",
                "MIKIに会いにきてください",
                "まずはお気軽にDMでご連絡ください",
                "お気軽にDMでご連絡ください",
            ]
            cta_body = slide.get("body", "")
            for phrase in CTA_BANNED_PHRASES:
                if phrase in cta_body:
                    results.append(
                        (False, f"スライド{i}（CTA）body: 禁止フレーズ「{phrase}」が含まれています\n"
                                f"  → 「MIKIにお任せください。」に変更してください")
                    )
                    break
            else:
                if cta_body:
                    results.append((True, f"スライド{i}（CTA）body 禁止フレーズなし ✓"))

        # 5. タイトルにMIKIを使う場合、幼稚な表現チェック（警告のみ）
        naive_patterns = ["MIKIが大好きな", "MIKIのおすすめ！", "MIKIが癒して", "MIKIのお気に入り"]
        if any(p in title for p in naive_patterns):
            results.append((False, f"スライド{i}: タイトルのMIKI使用が幼稚な印象を与える可能性— 確認してください: 「{title}」"))

    # スライド枚数チェック（post_style 別）。
    # 定義はこのファイルの POST_STYLE_MAX_SLIDES で、create_post.py がそれを
    # import して画像を作る前に例外で止める。ここは校閲時にも同じ網をかけるための二重化。
    limit = POST_STYLE_MAX_SLIDES.get(post_style, POST_STYLE_MAX_SLIDES["standard"])
    footer_note = ("末尾固定2枚を除く" if post_style not in NO_FOOTER_POST_STYLES
                   else "末尾固定2枚は付かない")
    if len(slides) > limit:
        results.append((False, f"スライドが{len(slides)}枚あります"
                               f"— post_style=\"{post_style}\" は{limit}枚以内（{footer_note}）"))
    else:
        results.append((True, f"スライド枚数: {len(slides)}枚"
                              f"（post_style={post_style} / 上限{limit}枚）✓"))

    # flipbook / phrase は末尾固定2枚が付かないため、CTAスライドが唯一の予約導線。
    # 無いと check_lp_guidance() も CTA固定文言チェックも見る対象を失う。
    if post_style in NO_FOOTER_POST_STYLES:
        last_type = slides[-1].get("type") if slides else None
        if last_type != "cta":
            results.append((False,
                            f"post_style=\"{post_style}\" の最後のスライドが"
                            f"type=\"{last_type}\" です— 末尾は cta 型が必須"))
        else:
            results.append((True, f"末尾がCTAスライド（post_style={post_style}）✓"))
            # 案Bの投稿の最後だけクリーム帯になると質感が切り替わる
            if post_style == "tezukuri":
                results.extend(check_tezukuri_design(slides))
            elif slides[-1].get("layout") != "photo":
                results.append((False, f"post_style=\"{post_style}\" の最後のCTAに "
                                       f"\"layout\": \"photo\" がありません— 最後の1枚だけ質感が変わる"))

    if post_style != "mosaic":
        stray = [i for i, s in enumerate(slides, 1) if s.get("type") == "tile"]
        if stray:
            results.append((False, f"スライド{', '.join(map(str, stray))}: type=\"tile\" は "
                                   f"post_style=\"mosaic\" 専用— 現在は \"{post_style}\""))

    if post_style == "mosaic":
        n_tiles = sum(1 for s in slides if s.get("type") == "tile")
        if n_tiles != MOSAIC_TILE_COUNT:
            results.append((False, f"mosaic の tile が{n_tiles}枚です— "
                                   f"ちょうど{MOSAIC_TILE_COUNT}枚でないと区画がそろわない"))
        else:
            results.append((True, f"mosaic の tile {n_tiles}枚 ✓"))

    return results


def check_tezukuri_design(slides: list) -> list[tuple[bool, str]]:
    """手づくりデザインの投稿が1つのデザインにそろい、CTA の layout が同じデザインか。"""
    designs = set()
    for i, s in enumerate(slides, 1):
        t = s.get("type")
        if t == "cta":
            d = s.get("layout") if s.get("layout") in TEZUKURI_DESIGN_TYPES else None
        else:
            d = next((k for k, v in TEZUKURI_DESIGN_TYPES.items() if t in v), None)
        if d is None:
            return [(False, f"スライド{i}: post_style=\"tezukuri\" で使えない型・layout です"
                            f"（type=\"{t}\" / layout=\"{s.get('layout')}\"）")]
        designs.add(d)
    if len(designs) != 1:
        return [(False, f"1つの投稿に複数のデザインが混ざっています: {' / '.join(sorted(designs))}")]
    return [(True, f"手づくりデザイン（{designs.pop()}）でそろっている ✓")]


# ───────── 試すこと（trial） ─────────
# 投稿ごとに1つだけ「試すこと」を書く（2026-11-01〜）。ダッシュボードの振り返りが
# 「何を試して、どの投稿のどこに入れて、結果どうだったか」をつなぐための項目。
# 変えてよい項目（lever）はここが唯一の正。投稿を作るときに変えられないもの
# （投稿時刻・CTAの文言・枚数の上限・プロフィール文・リール・LP）は項目自体を置かない
# ＝提案できない。create_post.py と dashboard/fetch_dashboard_data.py はここを import する。
TRIAL_LEVERS = {
    "topic": "話題・テーマ",
    "cover": "表紙",
    "structure": "中身の構成",
    "post_style": "投稿の型",
    "caption": "キャプションの書き出し",
    "photo": "写真（2枚目以降）",
    "hashtags": "ハッシュタグ",
}
TRIAL_NONE = "none"
# 狙う数字。LP は投稿ごとに分けられないので入れない（週単位でだけ見る）
TRIAL_METRICS = {
    "reach": "届いた人",
    "saved": "保存率",
    "profile_visits": "プロフィールを見た率",
    "follows": "フォロー",
}
# 投稿を作るときに変えられない項目の言い方。trial.what と振り返りの「次に試すこと」に出てきたら止める。
# lever の列挙だけだと「lever は表紙、中身は『18時に投稿する』」のような抜け道が残るため
# （dashboard/review_inputs.py の check もここを使う。同じ一覧を2か所に持たない）
_WHEN = r"(\d{1,2}\s*時(台|半)?|朝|昼|夕方|夜|深夜|[月火水木金土日]曜日?|平日|週末)"
FIXED_ITEM_PATTERNS = (
    (re.compile(_WHEN + r"(に|の|から|ごろ|頃)?(投稿|配信|公開|出す|出し)"), "投稿の時間・曜日"),
    (re.compile(r"投稿(する)?(時間|時刻|曜日|頻度|本数|間隔|日時)|(曜日|時間帯|時刻)を(変え|ずら|移)"), "投稿の時間・曜日"),
    (re.compile(r"CTA|予約(導線|リンク|ボタン)|20\s*[%％]\s*(OFF|オフ)", re.IGNORECASE), "CTAの文言"),
    (re.compile(r"プロフィール(文|の文|欄)|自己紹介文"), "プロフィール文"),
    (re.compile(r"リール"), "リール"),
    (re.compile(r"(?<![A-Za-z])LP(?![A-Za-z])|ランディング", re.IGNORECASE), "LP"),
    (re.compile(r"枚数の上限|上限(を|より)(超え|増や|多く)"), "枚数の上限"),
)


def fixed_items_in(text) -> list[str]:
    """text に出てくる「投稿を作るときに変えられない項目」の名前（重複なし）。"""
    text = unicodedata.normalize("NFKC", str(text or ""))
    return list(dict.fromkeys(label for pat, label in FIXED_ITEM_PATTERNS if pat.search(text)))


# 同じ施策を週をまたいで数えるための短い名前（例: cover-question）
TRIAL_TAG_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
TRIAL_TAG_MAX = 40
_QUOTE_RE = re.compile(r"「([^」]+)」")


def _trial_norm(text) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFC", str(text or "")))


def _trial_haystack(content: dict) -> str:
    """trial.where の「」を探す範囲。読者に見える文字と、写真・投稿の型の指定。"""
    parts = []
    for s in content.get("slides") or []:
        if isinstance(s, dict):
            parts.extend(_displayed_strings(s))
            parts.append(str(s.get("reuse_filename") or ""))
            parts.append(os.path.basename(str(s.get("local_path") or "")))
    parts += [str(content.get(k) or "") for k in ("caption", "hashtags")]
    parts.append(content.get("post_style") or "standard")
    # 区切りを入れて、フィールドのつなぎ目をまたいだ偶然の一致を防ぐ
    return "\x00".join(_trial_norm(p) for p in parts)


def check_trial(content: dict) -> list[tuple[bool, str]]:
    """この投稿で試すこと（trial）を検査する。

    where の「」の中の文言が今の内容に実在するかも見る。修正で表紙などを変えて
    試した箇所が消えたのに trial が古いままだと、ダッシュボードの判定が
    実際には入っていない施策の結果として数えてしまうため。
    """
    trial = content.get("trial")
    if not isinstance(trial, dict):
        return [(False, "trial（この投稿で試すこと）がありません— 試すことを1つ書いてください。"
                        "施策を入れない投稿は {\"lever\": \"none\", \"why\": \"理由\"}"
                        "（仕様は rules/content-schema.md）")]
    lever = str(trial.get("lever") or "").strip()
    if lever == TRIAL_NONE:
        why = str(trial.get("why") or "").strip()
        if not why:
            return [(False, "trial.lever=\"none\" のときは why に理由を書いてください")]
        return [(True, f"試すこと: なし（{why[:30]}）✓")]
    if lever not in TRIAL_LEVERS:
        return [(False, f"trial.lever=\"{lever}\" は投稿を作るときに変えられる項目ではありません"
                        f"（{' / '.join(TRIAL_LEVERS)} / {TRIAL_NONE} のみ）")]

    errors = []
    tag = str(trial.get("tag") or "").strip()
    if not (TRIAL_TAG_RE.fullmatch(tag) and len(tag) <= TRIAL_TAG_MAX):
        errors.append(f"trial.tag=\"{tag}\" は英小文字・数字・ハイフンの短い名前にしてください（例: cover-question）")
    for key in ("what", "why", "where"):
        if not str(trial.get(key) or "").strip():
            errors.append(f"trial.{key} が空です")
    fixed = fixed_items_in(trial.get("what"))
    if fixed:
        errors.append(f"trial.what は投稿を作るときに変えられない項目に見えます（{'・'.join(fixed)}）"
                      "— 変えられることだけを試してください")
    metric = str(trial.get("metric") or "").strip()
    if metric not in TRIAL_METRICS:
        errors.append(f"trial.metric=\"{metric}\" は不正です（{' / '.join(TRIAL_METRICS)} のみ）")
    where = str(trial.get("where") or "")
    quotes = [q for q in _QUOTE_RE.findall(where) if _trial_norm(q)]
    if where.strip() and not quotes:
        errors.append("trial.where に、反映した箇所の文言を「」で1つ以上入れてください"
                      "（例: スライド1の表紙タイトル「…」）")
    haystack = _trial_haystack(content)
    for q in quotes:
        if _trial_norm(q) not in haystack:
            errors.append(f"trial.where の「{q}」が今の内容に見つかりません— 修正で変わったなら trial も直してください")
    if errors:
        return [(False, e) for e in errors]
    what = str(trial.get("what")).strip()
    return [(True, f"試すこと: {TRIAL_LEVERS[lever]}｜{what[:30]}（狙い: {TRIAL_METRICS[metric]}）✓")]


def check_alt_text(alt_text: str) -> tuple[bool, str]:
    if not alt_text or not alt_text.strip():
        return False, "alt_text が設定されていません"
    # キーワード羅列判定（スペース区切りで短い単語が4つ以上→警告）
    words = alt_text.strip().split()
    avg_len = sum(len(w) for w in words) / max(len(words), 1)
    if len(words) >= 4 and avg_len < 4:
        return False, f"alt_text がキーワード羅列に見えます— 短い文章で記述してください: 「{alt_text}」"
    return True, f"alt_text ✓"


def check_revision_applied(caption: str, body_texts: list[str], revision_instruction: str) -> list[tuple[bool, str]]:
    """修正依頼の指示が実際に反映されているか簡易チェック"""
    results = []
    instruction_lower = revision_instruction

    # よくある修正フレーズのチェック
    checks = [
        ("MIKIにお任せください♪", ["MIKIにお任せください♪"]),
        ("MIKIにお任せください", ["MIKIにお任せください"]),
    ]
    for phrase, keywords in checks:
        if phrase in instruction_lower:
            found_in_caption = any(k in caption for k in keywords)
            found_in_body = any(any(k in b for k in keywords) for b in body_texts)
            if not found_in_caption and not found_in_body:
                results.append((False, f"修正依頼に「{phrase}」が含まれていますが、キャプション・スライド本文に見つかりません"))
            else:
                results.append((True, f"修正依頼「{phrase}」の反映確認 ✓"))

    # 「MIKIに会いに来てください」が残っていないか
    if "MIKIに会いに来てください" in caption:
        results.append((False, "キャプションに「MIKIに会いに来てください」が残っています— 修正依頼の対象フレーズを確認してください"))

    return results


# スライドとキャプションの食い違い検査で比べるフィールド（CTAの固定文言は対象外でも害はない）
SLIDE_TEXT_FIELDS = ("title", "text", "body", "items", "footer", "subtitle", "tag", "phrase", "note")
# 比較前に落とす文字。改行・句読点だけの修正は「言い回しが消えた」と数えない
_SYNC_STRIP_RE = re.compile(r"[\s、。，．,.！!？?・「」『』（）()〜~ー—\-]")
# 消えた範囲がこれより短い・ひらがなだけなら、そのままでは照合しない（「ください」等の誤検知を避ける）
MIN_REMOVED_PHRASE = 4
# 短い差し替え（「週3回」→「週5回」「解消」→「改善」）は前後をこの文字数ずつ足して照合する
SHORT_PHRASE_CONTEXT = 2
# 変更箇所どうしの間がこの文字数以下なら1つの言い回しとしても照合する
#（「いつもより控えめに」→「控えましょう」は「いつもより」「めに」に割れるため）
MERGE_GAP = 3
# 前回版とスライド本文の一致度がこれ未満なら、同じ枠に入れ直した「別の投稿」とみなして比較しない
SAME_POST_MIN_RATIO = 0.3


def _sync_norm(value) -> str:
    return _SYNC_STRIP_RE.sub("", str(value or ""))


def _slide_plain_text(slide: dict) -> str:
    parts = []
    for key in SLIDE_TEXT_FIELDS:
        v = slide.get(key)
        items = v if isinstance(v, list) else [v]
        for x in items:
            if isinstance(x, dict):
                parts.extend(str(y) for y in x.values() if y)
            elif x:
                parts.append(str(x))
    # 区切りを入れて、フィールドのつなぎ目をまたいだ偶然の一致を防ぐ
    return "\x00".join(_sync_norm(p) for p in parts)


def _is_checkable(phrase: str) -> bool:
    return len(phrase) >= MIN_REMOVED_PHRASE and not re.fullmatch(r"[ぁ-ゖ]+", phrase)


def _removed_phrases(old: str, new: str) -> list[str]:
    """old から new で消えた（置き換わった）言い回しの候補を返す。

    個々の変更範囲と、近接する変更をまとめた範囲の両方を返す（まとめた範囲だけだと
    キャプション側が1文字違うだけで素通りするため）。短すぎる範囲は前後の文字を足す。
    """
    ops = [(i1, i2) for tag, i1, i2, _j1, _j2
           in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
           if tag in ("replace", "delete")]
    spans = list(ops)
    merged = []
    for i1, i2 in ops:
        if merged and i1 - merged[-1][1] <= MERGE_GAP:
            merged[-1][1] = i2
        else:
            merged.append([i1, i2])
    spans += [tuple(m) for m in merged]

    phrases = []
    for i1, i2 in spans:
        p = old[i1:i2]
        if not _is_checkable(p) and re.search(r"[一-龯々ァ-ヴ0-9０-９A-Za-z]", p):
            p = old[max(0, i1 - SHORT_PHRASE_CONTEXT):i2 + SHORT_PHRASE_CONTEXT]
        if _is_checkable(p) and p not in phrases:
            phrases.append(p)
    return phrases


def check_caption_follows_slides(content: dict, content_path: str = "") -> list[tuple[bool, str]]:
    """スライドを直した時、キャプションの同じ内容も直したかを検査する。

    前回校閲を通った版（content_baseline）と比べ、スライドから消えた言い回しが
    キャプションに残っていたら止める。キャプションはコードで書き換えない
    （機械的な置換は文章が崩れる）。直すのは content.json を書く側。
    並べ替え・移動で新しいスライドのどこかに残っている言い回しは対象外。
    """
    from content_baseline import load_baseline, slot_slug
    slug = slot_slug(content, content_path)
    prev = load_baseline(slug)
    if prev is None:
        return [(True, f"スライドとキャプションの整合: 前回版が無いため比較スキップ（{slug or '日時不明'}）")]

    caption_now = _sync_norm(content.get("caption"))
    caption_changed = caption_now != _sync_norm(prev.get("caption"))
    old_texts = [_slide_plain_text(s) for s in (prev.get("slides") or []) if isinstance(s, dict)]
    new_texts = [_slide_plain_text(s) for s in (content.get("slides") or []) if isinstance(s, dict)]
    all_new = "\x00".join(new_texts)
    ratio = difflib.SequenceMatcher(None, "\x00".join(old_texts), all_new, autojunk=False).ratio()
    if old_texts and ratio < SAME_POST_MIN_RATIO:
        return [(True, f"スライドとキャプションの整合: 前回版と別の投稿のため比較スキップ（一致度 {ratio:.2f}）")]

    results, changed = [], []
    for i, old_t in enumerate(old_texts):
        new_t = new_texts[i] if i < len(new_texts) else ""
        if old_t == new_t:
            continue
        changed.append(i + 1)
        for phrase in _removed_phrases(old_t, new_t):
            if phrase in caption_now and phrase not in all_new:
                results.append((False, f"スライド{i+1}から消した「{phrase}」がキャプションに残っています"
                                       f"— キャプションの同じ箇所も直してください"))
    if len(new_texts) > len(old_texts):
        changed.extend(range(len(old_texts) + 1, len(new_texts) + 1))
    if not changed:
        return [(True, "スライドとキャプションの整合: スライド本文の変更なし ✓")]
    if not results:
        note = "" if caption_changed else "（キャプションは前回のまま。スライドの変更が内容に関わるなら直すこと）"
        results.append((True, f"スライド{'・'.join(map(str, changed))}の変更とキャプションの整合 ✓{note}"))
    return results


def run_review(content_path: str, revision_instruction: str = "", origin: str = "chat"):
    with open(content_path, encoding="utf-8") as f:
        content = json.load(f)

    slides = content.get("slides", [])
    caption = content.get("caption", "")
    alt_text = content.get("alt_text", "")
    post_style = content.get("post_style") or "standard"

    all_results = []

    # post_style の値そのもの。typo だと枚数の網が standard の6枚で当たってしまい、
    # 「なぜか9枚で怒られる」という原因の読めない ❌ になる。
    if post_style not in VALID_POST_STYLES:
        all_results.append((False, f"post_style=\"{post_style}\" は不正です"
                                   f"（{' / '.join(sorted(VALID_POST_STYLES))} のみ・小文字）"))
        post_style = "standard"

    # キャプションチェック
    all_results.append(check_caption_seo_intro(caption))
    all_results.append(check_caption_seo_opener(caption))
    all_results.append(check_caption_emoji_count(caption))
    all_results.append(check_caption_forbidden_chars(caption))
    all_results.append(check_caption_has_cta(caption))

    # スライドチェック
    all_results.extend(check_slides(slides, post_style))

    # 料金・コース紹介で 20%OFF に触れたら対象外（ギフトチケット・ペアコース）も書く
    all_results.extend(check_discount_exclusion_on_slides(slides))

    # 背景画像の指定チェック（Drive優先・AI生成の暗黙採用を防ぐ）
    all_results.extend(check_backgrounds(slides))

    # 過去に使った画像は同じ位置で切り取る
    all_results.extend(check_image_positions(slides, content_path))

    # LP（プロフィールのリンク先ページ）への誘導は毎回入れる
    all_results.extend(check_lp_guidance(caption, slides))

    # alt_textチェック
    all_results.append(check_alt_text(alt_text))

    # この投稿で試すこと（ダッシュボードの振り返りが結果と結びつける）
    all_results.extend(check_trial(content))

    # 修正依頼反映チェック（指示がある場合のみ）
    if revision_instruction:
        body_texts = [s.get("text", "") + s.get("body", "") for s in slides]
        all_results.extend(check_revision_applied(caption, body_texts, revision_instruction))

    # スライドを直したのにキャプションが前回のままになっていないか。
    # --revision の有無に関わらず走らせる（付け忘れた回に古いキャプションが前回版として保存されないように）
    all_results.extend(check_caption_follows_slides(content, content_path))

    # 結果出力
    print("\n" + "=" * 50)
    print("📋 投稿校閲レポート")
    print("=" * 50)

    errors = [(ok, msg) for ok, msg in all_results if not ok]
    ok_items = [(ok, msg) for ok, msg in all_results if ok]

    if errors:
        print(f"\n❌ 問題あり: {len(errors)}件\n")
        for _, msg in errors:
            print(f"  ✗ {msg}")
    else:
        print("\n✅ 問題なし")

    if ok_items:
        print(f"\n✓ チェック通過: {len(ok_items)}件")
        for _, msg in ok_items:
            print(f"  ✓ {msg}")

    print("=" * 50 + "\n")
    if not errors:
        # 次の修正依頼で「スライドだけ直してキャプションが前回のまま」を検出する比較元
        from content_baseline import load_baseline, record_history, save_baseline, slot_slug
        prev = load_baseline(slot_slug(content, content_path))
        if save_baseline(content, content_path):
            # 自動作成のあとの修正を「どこが変わったか」と一緒に残す（ダッシュボードが読む）
            record_history(prev, content, content_path, revision_instruction, origin)
    return len(errors) == 0


if __name__ == "__main__":
    from content_baseline import ORIGIN_CHAT, ORIGINS
    parser = argparse.ArgumentParser(description="投稿内容の校閲チェック")
    parser.add_argument("content_file", nargs="?", default="content.json", help="content.jsonのパス")
    parser.add_argument("--revision", default="", help="修正依頼文（修正依頼処理後に指定）")
    parser.add_argument("--origin", choices=ORIGINS, default=ORIGIN_CHAT,
                        help="誰の版か。週次タスクの自動作成は weekly（修正の記録で自動作成版とご本人の修正を分ける）")
    args = parser.parse_args()

    ok = run_review(args.content_file, args.revision, args.origin)
    sys.exit(0 if ok else 1)
