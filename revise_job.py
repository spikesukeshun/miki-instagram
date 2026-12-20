"""プレビューの「修正を頼む」から届いた依頼を処理するための道具。

GitHub Actions の revise.yml の中で、この順に使う:

    python revise_job.py list          # 届いている依頼を JSON で出し、この実行の担当（処理中）にする
    （Claude Code が content_{slug}.json を直す → create_post.py → 目視 → review_post.py --revision）
    python revise_job.py done --row N --note "直したこと"    # 直し終わった印を付ける（まだシート・LINEは触らない）
    python revise_job.py ask  --row N --question "確認したいこと"  # 直さずに、確認をLINEで返す
    python revise_job.py done-files    # 保存する content ファイルの一覧（直し終わった分だけ）
    （ワークフローが content を main に保存）
    python revise_job.py finish        # 保存できた分を「修正済み（確認待ち）」にして、LINEで2人に知らせる
    python revise_job.py fail          # この実行の担当で終わらなかった依頼を「失敗」にして知らせる

依頼の置き場所は「修正依頼」タブ（Apps Script の approval.gs が書き込む）。
シート1 は A〜H のまま。ここで書き換えるのは G列（ステータス）だけ。
直している間、create_post.py は REGISTER_STATUS=修正依頼 でシートに書くので、承認できない。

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
DONE_FILE = os.getenv("REVISE_DONE_FILE", "/tmp/revise_done.json")
ASK_FILE = os.getenv("REVISE_ASK_FILE", "/tmp/revise_ask.json")


def run_tag() -> str:
    """この実行の印。処理中の依頼のメモ欄に入れ、fail が他の実行の依頼を巻き込まないようにする。"""
    return "run:" + (os.getenv("GITHUB_RUN_ID") or "local")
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
                        "instruction": r[2].strip(), "state": r[3].strip(), "note": r[4].strip()})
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
    lines = "\n".join(f"・{label_of(x['post_datetime'])}：{short(x['instruction'], 40)}"
                      + (f"\n　→ {x['reason']}" if x.get("reason") else "") for x in items)
    return (f"⚠️ 修正を最後まで終えられませんでした\n\n{lines}\n\n"
            f"シートのステータスは「承認済み」にはしていないので、このまま自動で投稿されることはありません。\n"
            f"しゅんすけさんが原因を確認します。")


def finish_decision(main_status: str, post_datetime: str, now: datetime, newer_pending: bool) -> tuple:
    """保存できた依頼をシートでどう締めるか。(結果, シート1に書くステータス or None, 理由)

    - 直している間はシート1が「修正依頼」のはず。違う（投稿済み・エラー・手で変えた）なら触らない
    - 投稿日時を過ぎていたら触らない
    - 同じ投稿にまだ依頼が残っていれば「修正依頼」のまま（直す前の内容を承認できないように）
    """
    if main_status is None:
        return "fail", None, "シート1に投稿の行が見つかりません"
    if main_status != "修正依頼":
        return "fail", None, f"シート1のステータスが「{main_status}」に変わっていたので、触っていません"
    when = datetime.strptime(post_datetime, "%Y/%m/%d %H:%M").replace(tzinfo=JST)
    if when <= now:
        return "fail", None, "投稿日時を過ぎていたので、触っていません"
    if newer_pending:
        return "keep", None, "続けて届いた依頼も直してから、お知らせします"
    return "done", "修正済み（確認待ち）", ""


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


def _mine(tab) -> list:
    """この実行が担当している（処理中にした）依頼。"""
    return [x for x in pending_requests(tab.get_all_values())
            if x["state"] == "処理中" and x["note"].startswith(run_tag())]


def _find_mine(tab, row: int) -> dict:
    hits = [x for x in _mine(tab) if x["row"] == row]
    if not hits:
        sys.exit(f"修正依頼タブの {row} 行目は、この実行の担当ではありません")
    return hits[0]


def _load(path: str) -> list:
    try:
        return json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _load_done() -> list:
    return _load(DONE_FILE)


def cmd_list(_args):
    tab = _tab(_book())
    items = [x for x in pending_requests(tab.get_all_values())
             if x["state"] == "受付" or x["note"].startswith(run_tag())]
    for x in items:
        _set_state(tab, x["row"], "処理中", run_tag())
        status, _ = _main_row(x["post_datetime"])
        x["sheet_status"] = status
        x["content_file"] = f"content_{slug_of(x['post_datetime'])}.json"
        x["content_exists"] = os.path.exists(x["content_file"])
        x.pop("note", None)
    print(json.dumps(items, ensure_ascii=False, indent=2))


def cmd_done(args):
    tab = _tab(_book())
    x = _find_mine(tab, args.row)
    done = [d for d in _load_done() if d["row"] != args.row]
    done.append({"row": args.row, "post_datetime": x["post_datetime"], "instruction": x["instruction"],
                 "note": args.note, "content_file": f"content_{slug_of(x['post_datetime'])}.json"})
    json.dump(done, open(DONE_FILE, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"直し終わりの印を付けました: {x['post_datetime']}（保存のあとでシートとLINEに反映）")


def cmd_done_files(_args):
    for f in sorted({d["content_file"] for d in _load_done()}):
        print(f)


def cmd_ask(args):
    """直さずに確認を返す。LINE はあとの手順（send-asks）が送る（直している間は LINE の鍵を渡さないため）。"""
    tab = _tab(_book())
    x = _find_mine(tab, args.row)
    _set_state(tab, args.row, "要確認", args.question)
    asks = [a for a in _load(ASK_FILE) if a["row"] != args.row]
    asks.append({"row": args.row, "post_datetime": x["post_datetime"], "instruction": x["instruction"],
                 "question": args.question})
    json.dump(asks, open(ASK_FILE, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"要確認: {x['post_datetime']}（LINEはあとで送ります）")


def cmd_send_asks(_args):
    from line_notify import send_line_message
    for a in _load(ASK_FILE):
        _, url = _main_row(a["post_datetime"])
        send_line_message(ask_message(a["post_datetime"], a["instruction"], a["question"], url or ""))
    print(f"確認のLINE: {len(_load(ASK_FILE))}件")


def cmd_finish(_args):
    from line_notify import send_line_message
    from register_post import update_spreadsheet_row
    tab = _tab(_book())
    done = _load_done()
    done_rows = {d["row"] for d in done}
    now = datetime.now(JST)
    failed = []
    for d in done:
        mine = [x for x in _mine(tab) if x["row"] == d["row"]]
        if not mine:
            continue
        status, _ = _main_row(d["post_datetime"])
        newer = any(x["post_datetime"] == d["post_datetime"] and x["row"] not in done_rows
                    for x in pending_requests(tab.get_all_values()))
        result, new_status, reason = finish_decision(status, d["post_datetime"], now, newer)
        if result == "fail":
            _set_state(tab, d["row"], "失敗", reason)
            failed.append(dict(d, reason=reason))
            continue
        if new_status and not update_spreadsheet_row(d["post_datetime"], status=new_status):
            _set_state(tab, d["row"], "失敗", "シート1を更新できませんでした")
            failed.append(dict(d, reason="シート1を更新できませんでした"))
            continue
        _set_state(tab, d["row"], "完了", d["note"] if result == "done" else d["note"] + "（" + reason + "）")
        if result == "done":
            _, url = _main_row(d["post_datetime"])
            send_line_message(done_message(d["post_datetime"], d["instruction"], d["note"], url))
        print(f"{'完了' if result == 'done' else '完了（続きあり）'}: {d['post_datetime']}")
    if failed:
        send_line_message(fail_message(failed))


def cmd_fail(_args):
    from line_notify import send_line_message
    tab = _tab(_book())
    items = _mine(tab)
    for x in items:
        _set_state(tab, x["row"], "失敗", "途中で止まりました（" + run_tag() + "）")
    if items:
        send_line_message(fail_message(items))
    print(f"失敗にした依頼: {len(items)}件")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    d = sub.add_parser("done"); d.add_argument("--row", type=int, required=True); d.add_argument("--note", required=True)
    a = sub.add_parser("ask"); a.add_argument("--row", type=int, required=True); a.add_argument("--question", required=True)
    sub.add_parser("done-files")
    sub.add_parser("send-asks")
    sub.add_parser("finish")
    sub.add_parser("fail")
    args = p.parse_args()
    {"list": cmd_list, "done": cmd_done, "ask": cmd_ask, "done-files": cmd_done_files, "send-asks": cmd_send_asks,
     "finish": cmd_finish, "fail": cmd_fail}[args.cmd](args)


if __name__ == "__main__":
    main()
