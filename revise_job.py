"""プレビューの「修正を頼む」から届いた依頼を処理するための道具。

GitHub Actions の revise.yml の中で、Claude Code がこの順に使う:

    python revise_job.py list                       # 届いている依頼を JSON で出す（「処理中」にする）
    （content_{slug}.json を直す → create_post.py → review_post.py --revision）
    python revise_job.py done --row N --note "直したこと"   # シートを「修正済み（確認待ち）」にし、LINEで2人に知らせる
    python revise_job.py ask  --row N --question "確認したいこと"  # 直さずに、確認をLINEで返す
    python revise_job.py fail                       # 途中で止まった依頼を「失敗」にして知らせる（ワークフローが呼ぶ）

依頼の置き場所は「修正依頼」タブ（Apps Script の approval.gs が書き込む）。
シート1 は A〜H のまま。ここで書き換えるのは G列（ステータス）だけ。

⚠️ H列のURLには合言葉（#k=...）が付いている。ログに出さないこと（LINEの本文にだけ入れる）。
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone

TAB = "修正依頼"
# 修正依頼タブの列: A=受付日時 B=投稿日時 C=指示 D=状態 E=メモ
COL_STATE = 4
COL_NOTE = 5
PENDING = ("受付", "処理中")
JST = timezone(timedelta(hours=9))
WEEK = "月火水木金土日"


def slug_of(post_datetime: str) -> str:
    return post_datetime.replace("/", "-").replace(" ", "-").replace(":", "")


def label_of(post_datetime: str) -> str:
    """'2026/12/21 22:00' → '12/21（月）22:00'"""
    d = datetime.strptime(post_datetime, "%Y/%m/%d %H:%M")
    return f"{d.month}/{d.day}（{WEEK[d.weekday()]}）{d:%H:%M}"


def short(text: str, n: int = 80) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n] + "…"


def pending_requests(rows: list) -> list:
    """タブの全行（見出し込み）から、未処理の依頼を古い順に返す。"""
    out = []
    for i, r in enumerate(rows[1:], start=2):
        r = list(r) + [""] * 5
        if r[1].strip() and r[2].strip() and r[3].strip() in PENDING:
            out.append({"row": i, "received": r[0], "post_datetime": r[1].strip(),
                        "instruction": r[2].strip(), "state": r[3].strip()})
    return out


def done_message(post_datetime: str, instruction: str, note: str, url: str) -> str:
    return (f"✏️ 修正が終わりました\n\n"
            f"{label_of(post_datetime)} の投稿\n"
            f"依頼：{short(instruction)}\n"
            f"直したこと：{short(note, 160)}\n\n"
            f"プレビューを確認してください👇\n{url}\n\n"
            f"よければ、プレビューの下の「承認する」を押してください。")


def ask_message(post_datetime: str, instruction: str, question: str, url: str) -> str:
    return (f"❓ 修正の前に確認させてください\n\n"
            f"{label_of(post_datetime)} の投稿\n"
            f"依頼：{short(instruction)}\n\n"
            f"{short(question, 300)}\n\n"
            f"プレビューの「修正を頼む」から、もう一度くわしく送ってください👇\n{url}")


def fail_message(items: list) -> str:
    lines = "\n".join(f"・{label_of(x['post_datetime'])}：{short(x['instruction'], 40)}" for x in items)
    return (f"⚠️ 修正が途中で止まりました\n\n{lines}\n\n"
            f"この投稿は「修正依頼」のままなので、自動では投稿されません。\n"
            f"しゅんすけさんが原因を確認します。")


# ---- ここから下はシート・LINE を触る ----

def _book():
    from register_post import get_sheet
    return get_sheet().spreadsheet


def _tab(book):
    return book.worksheet(TAB)


def _set_state(tab, row: int, state: str, note: str = ""):
    tab.update(f"D{row}:E{row}", [[state, note]])


def _main_row(post_datetime: str):
    """シート1 の該当行の (G, H) を返す。合言葉付きのURLなので表示しないこと。"""
    from register_post import get_sheet
    for r in get_sheet().get_all_values()[1:]:
        if r and r[0] == post_datetime:
            r = list(r) + [""] * 8
            return r[6], r[7]
    return None, None


def _find(tab, row: int) -> dict:
    hits = [x for x in pending_requests(tab.get_all_values()) if x["row"] == row]
    if not hits:
        sys.exit(f"修正依頼タブの {row} 行目に、未処理の依頼がありません")
    return hits[0]


def cmd_list(_args):
    book = _book()
    tab = _tab(book)
    items = pending_requests(tab.get_all_values())
    for x in items:
        if x["state"] != "処理中":
            _set_state(tab, x["row"], "処理中")
        status, _ = _main_row(x["post_datetime"])
        x["sheet_status"] = status
        x["content_file"] = f"content_{slug_of(x['post_datetime'])}.json"
        x["content_exists"] = os.path.exists(x["content_file"])
    print(json.dumps(items, ensure_ascii=False, indent=2))


def cmd_done(args):
    from line_notify import send_line_message
    from register_post import update_spreadsheet_row
    tab = _tab(_book())
    x = _find(tab, args.row)
    if not update_spreadsheet_row(x["post_datetime"], status="修正済み（確認待ち）"):
        sys.exit("シート1 に投稿の行が見つかりません")
    _set_state(tab, args.row, "完了", args.note)
    _, url = _main_row(x["post_datetime"])
    send_line_message(done_message(x["post_datetime"], x["instruction"], args.note, url))
    print(f"完了: {x['post_datetime']}")


def cmd_ask(args):
    from line_notify import send_line_message
    tab = _tab(_book())
    x = _find(tab, args.row)
    _set_state(tab, args.row, "要確認", args.question)
    _, url = _main_row(x["post_datetime"])
    send_line_message(ask_message(x["post_datetime"], x["instruction"], args.question, url or ""))
    print(f"要確認: {x['post_datetime']}")


def cmd_fail(_args):
    from line_notify import send_line_message
    tab = _tab(_book())
    items = [x for x in pending_requests(tab.get_all_values()) if x["state"] == "処理中"]
    for x in items:
        _set_state(tab, x["row"], "失敗", "ワークフローが途中で止まりました")
    if items:
        send_line_message(fail_message(items))
    print(f"失敗にした依頼: {len(items)}件")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    d = sub.add_parser("done"); d.add_argument("--row", type=int, required=True); d.add_argument("--note", required=True)
    a = sub.add_parser("ask"); a.add_argument("--row", type=int, required=True); a.add_argument("--question", required=True)
    sub.add_parser("fail")
    args = p.parse_args()
    {"list": cmd_list, "done": cmd_done, "ask": cmd_ask, "fail": cmd_fail}[args.cmd](args)


if __name__ == "__main__":
    main()
