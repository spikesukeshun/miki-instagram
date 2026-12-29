"""プレビューの「修正を頼む」から届いた依頼を処理するための道具。

GitHub Actions の revise.yml の中で、この順に使う:

    python revise_job.py list          # 届いている依頼を JSON で出し、この実行の担当（処理中）にする
    （Claude Code が content_{slug}.json を直す → create_post.py → 目視 → review_post.py --revision）
    python revise_job.py done --row N --note "直したこと"    # 直し終わった印を付ける（まだシート・LINEは触らない）
    python revise_job.py ask  --row N --question "確認したいこと"  # 直さずに、確認をLINEで返す
    python revise_job.py left          # done も ask もしていない依頼だけを revise_requests.json に残す（もう一度 Claude に渡す）
    python revise_job.py done-files    # 保存する content ファイルの一覧（直し終わった分だけ）
    （ワークフローが content を main に保存）
    python revise_job.py finish        # 保存できた分を「修正済み（確認待ち）」にして、LINEで2人に知らせる
    python revise_job.py rollback --saved true|false  # 保存できなかった投稿のプレビュー・画像・シートを、直す前に戻す
    python revise_job.py fail          # この実行の担当で終わらなかった依頼を「失敗」にして知らせる

直している間に create_post.py がプレビュー・画像（main）・シート1を書き換えるので、途中で止まると
「content は直す前なのに、プレビューと投稿される画像は途中まで直したもの」になる。
list が直す前の状態（main のコミットとシート1の行）を控え、rollback がそこへ戻す。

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
# 直す前の控え（シート1の行は H に合言葉付きURLがあるので、リポジトリの外に置く・表示しない）
SNAPSHOT_FILE = os.getenv("REVISE_SNAPSHOT_FILE", "/tmp/revise_snapshot.json")
ROLLBACK_FILE = os.getenv("REVISE_ROLLBACK_FILE", "/tmp/revise_rollback.json")
# シート1で戻す列（A=日時・B=メニューは変わらない。G=ステータスは「修正依頼」のまま残して承認させない）
RESTORE_COLS = {"filename": 2, "caption": 3, "hashtags": 4, "memo": 5, "preview_url": 7}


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


CLOSED = ("完了", "失敗")


def all_requests(rows: list) -> list:
    """タブの全行（見出し込み）から、依頼を全部（状態を問わず）返す。"""
    out = []
    for i, r in enumerate(rows[1:], start=2):
        r = list(r) + [""] * 5
        if r[1].strip() and r[2].strip():
            out.append({"row": i, "received": r[0], "post_datetime": r[1].strip(),
                        "instruction": r[2].strip(), "state": r[3].strip(), "note": r[4].strip()})
    return out


def open_after(requests: list, post_datetime: str, last_row: int) -> bool:
    """同じ投稿に、last_row より後の未解決の依頼（受付・処理中・要確認・送信失敗など）があるか。"""
    return any(x["post_datetime"] == post_datetime and x["row"] > last_row and x["state"] not in CLOSED
               for x in requests)


def superseded(requests: list, post_datetime: str, last_row: int, done_rows: set) -> list:
    """同じ投稿の、last_row より前に残っている未解決の依頼（要確認・送信失敗など）。後の依頼で直したので閉じてよい。"""
    return [x for x in requests if x["post_datetime"] == post_datetime and x["row"] < last_row
            and x["row"] not in done_rows and x["state"] not in CLOSED and x["state"] != "処理中"]


def pending_requests(rows: list) -> list:
    """タブの全行（見出し込み）から、未処理の依頼を古い順に返す。"""
    out = []
    for i, r in enumerate(rows[1:], start=2):
        r = list(r) + [""] * 5
        if r[1].strip() and r[2].strip() and r[3].strip() in PENDING:
            out.append({"row": i, "received": r[0], "post_datetime": r[1].strip(),
                        "instruction": r[2].strip(), "state": r[3].strip(), "note": r[4].strip()})
    return out


def list_url(preview_url: str, post_datetime: str) -> str:
    """シートH列のプレビューURL → 一覧ページ（docs/posts/）の、その投稿の画面のURL。LINE のリンクに使う。

    合言葉（#k=...）は引き継ぐ。LINE の中のブラウザは保存場所が別なので、付いていないと貼り付けを求められる。
    形が違うURL（空・手で書き換えた）は、そのまま返す。
    """
    preview_url = preview_url or ""   # 行が消えていて None でも、お知らせは止めない
    slug = slug_of(post_datetime)
    page, mark, key = preview_url.partition("#")
    root, found, _ = page.partition(f"/{slug}/")
    return f"{root}/posts/?p={slug}{mark}{key}" if found else preview_url


def done_message(post_datetime: str, instruction: str, note: str, url: str) -> str:
    return (f"✏️ 修正が終わりました\n\n"
            f"{label_of(post_datetime)} の投稿\n"
            f"依頼：{short(instruction)}\n"
            f"直したこと：{short(note, 160)}\n\n"
            f"こちらから確認してください👇\n{list_url(url, post_datetime)}\n\n"
            f"よければ、画面の下の「承認する」を押してください。")


def ask_message(post_datetime: str, instruction: str, question: str, url: str) -> str:
    return (f"❓ 修正の前に確認させてください\n\n"
            f"{label_of(post_datetime)} の投稿\n"
            f"依頼：{short(instruction)}\n\n"
            f"{short(question, 300)}\n\n"
            f"こちらを開いて「修正を頼む」から、もう一度くわしく送ってください👇\n{list_url(url, post_datetime)}")


def fail_message(items: list, rolled_back: bool = False) -> str:
    lines = "\n".join(f"・{label_of(x['post_datetime'])}：{short(x['instruction'], 40)}"
                      + (f"\n　→ {x['reason']}" if x.get("reason") else "") for x in items)
    back = "プレビューと画像は、修正を頼む前の状態に戻しています。\n" if rolled_back else ""
    return (f"⚠️ 修正を最後まで終えられませんでした\n\n{lines}\n\n{back}"
            f"シートのステータスは「承認済み」にはしていないので、このまま自動で投稿されることはありません。\n"
            f"しゅんすけさんが原因を確認します。")


def unsettled_posts(mine: list, done: list, asks: list = ()) -> set:
    """保存してはいけない投稿。

    content ファイルは投稿ごとに1つなので、同じ投稿に直し終わった依頼があっても、
    - done も ask もしていない依頼（途中で止まった）の書きかけ
    - ask にした依頼の書きかけ（戻してから ask する決まりだが、戻し忘れを確かめられない）
    が混ざっているかもしれない。こういう投稿は保存せず、直し終わりも「失敗」にして直す前へ戻す。
    """
    done_rows = {d["row"] for d in done}
    return ({x["post_datetime"] for x in mine if x["row"] not in done_rows}
            | {a["post_datetime"] for a in asks})


def settled_done(mine: list, done: list, asks: list = ()) -> list:
    """保存してよい直し終わり（同じ投稿に途中の依頼も ask も無いもの）。"""
    bad = unsettled_posts(mine, done, asks)
    return [d for d in done if d["post_datetime"] not in bad]


def last_words(data) -> str:
    """claude-code-action の実行記録から、Claude の最後の返事を短くして返す（シートのメモ用）。"""
    msgs = data if isinstance(data, list) else [data]
    for m in reversed(msgs):
        if isinstance(m, dict) and m.get("type") == "result":
            return short(m.get("result") or "", 150)
    return ""


def rollback_targets(snapshot_posts: list, done: list, saved: bool) -> list:
    """戻す投稿。content を main に保存できた投稿は戻さない（プレビューと content が揃っている）。"""
    saved_posts = {d["post_datetime"] for d in done} if saved else set()
    return [p for p in snapshot_posts if p not in saved_posts]


def restore_fields(before: list, now: list):
    """シート1の行を直す前へ戻すための update_spreadsheet_row の引数。戻さないときは None。

    ステータスが「修正依頼」でなければ、直している間に誰かが触ったので何もしない。
    """
    before = list(before) + [""] * 8
    now = list(now) + [""] * 8
    if now[6].strip() != "修正依頼":
        return None
    return {k: before[i] for k, i in RESTORE_COLS.items() if before[i] != now[i]}


def finish_decision(main_status, post_datetime: str, now: datetime, newer_pending: bool) -> tuple:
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
    """スプレッドシート全体（タブを選ぶため）。gspread 6.0 の Worksheet には .spreadsheet が無いので開き直す。"""
    import gspread
    from sheet_client import SCOPES, Credentials, _with_retry

    def _open():
        creds = Credentials.from_service_account_file("credentials.json", scopes=SCOPES)
        return gspread.authorize(creds).open_by_key(os.environ["SPREADSHEET_ID"])
    return _with_retry("スプレッドシート取得", _open, 3, 5)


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


def _git(*args, cwd=None, check=True):
    import subprocess
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, text=True)


def _save_snapshot(items: list):
    """直す前の main のコミットと、シート1の該当行を控える（rollback 用）。"""
    from register_post import get_sheet
    posts = sorted({x["post_datetime"] for x in items})
    rows = {r[0]: r[:8] for r in get_sheet().get_all_values()[1:] if r}
    # 作業中のチェックアウトではなく、今の origin/main を「直す前」とする（取得からここまでの間に進んでいてもよいように）
    _git("fetch", "-q", "origin", "main")
    snap = {"sha": _git("rev-parse", "FETCH_HEAD").stdout.strip(),
            "posts": {p: rows.get(p) for p in posts}}
    json.dump(snap, open(SNAPSHOT_FILE, "w", encoding="utf-8"), ensure_ascii=False)


def cmd_list(_args):
    tab = _tab(_book())
    items = [x for x in pending_requests(tab.get_all_values())
             if x["state"] == "受付" or x["note"].startswith(run_tag())]
    _save_snapshot(items)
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
    mine = _mine(_tab(_book()))
    for f in sorted({d["content_file"] for d in settled_done(mine, _load_done(), _load(ASK_FILE))}):
        print(f)


def cmd_left(_args):
    """done も ask もしていない依頼だけを revise_requests.json に残し、件数を出す（もう一度 Claude に渡すため）。"""
    done_rows = {d["row"] for d in _load_done()}
    left_rows = {x["row"] for x in _mine(_tab(_book())) if x["row"] not in done_rows}
    items = [x for x in _load("revise_requests.json") if x["row"] in left_rows]
    json.dump(items, open("revise_requests.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(len(items))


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
    """保存できた分を、投稿ごとにまとめて締める（シート1の更新と LINE は投稿ごとに1回）。"""
    from line_notify import send_line_message
    from register_post import update_spreadsheet_row
    tab = _tab(_book())
    now = datetime.now(JST)
    mine = _mine(tab)
    mine_rows = {x["row"] for x in mine}
    # 同じ投稿に途中の依頼が残っていれば保存していないので、ここでは締めない（fail が失敗にする）
    done = [d for d in settled_done(mine, _load_done(), _load(ASK_FILE)) if d["row"] in mine_rows]
    failed = []
    for post_dt in sorted({d["post_datetime"] for d in done}):
        group = sorted((d for d in done if d["post_datetime"] == post_dt), key=lambda d: d["row"])
        rows = {d["row"] for d in group}
        last = max(rows)
        reqs = all_requests(tab.get_all_values())
        newer = open_after(reqs, post_dt, last)
        # 状態を読んでから書くまでの間を短くするため、書く直前に読み直す（Sheets API にはロックが無い）
        status, _ = _main_row(post_dt)
        result, new_status, reason = finish_decision(status, post_dt, now, newer)
        if result == "done" and not update_spreadsheet_row(post_dt, status=new_status):
            result, reason = "fail", "シート1を更新できませんでした"
        if result == "fail":
            for d in group:
                _set_state(tab, d["row"], "失敗", reason)
            failed.append(dict(group[-1], reason=reason))
            continue
        note = " / ".join(d["note"] for d in group)
        for d in group:
            _set_state(tab, d["row"], "完了", d["note"] if result == "done" else d["note"] + "（" + reason + "）")
        for x in superseded(reqs, post_dt, last, rows):
            _set_state(tab, x["row"], "完了", f"{last}行目の依頼でまとめて直しました")
        if result == "done":
            _, url = _main_row(post_dt)
            instruction = " / ".join(d["instruction"] for d in group)
            send_line_message(done_message(post_dt, instruction, note, url))
        print(f"{'完了' if result == 'done' else '完了（続きあり）'}: {post_dt}（{len(group)}件）")
    if failed:
        send_line_message(fail_message(failed))


def _restore_repo(sha: str, slugs: list) -> list:
    """main の generated/<slug>/ と docs/<slug>/ を sha の時点に戻してコミットする。戻したファイルを返す。

    作業中のチェックアウトには Claude が直した content などが残っているので、別の作業ツリーで行う。
    """
    import shutil
    import tempfile
    paths = [p for s in slugs for p in (f"generated/{s}", f"docs/{s}")]
    for attempt in range(1, 5):
        wt = tempfile.mkdtemp(prefix="revise-rollback-")
        try:
            _git("fetch", "-q", "origin", "main")
            _git("worktree", "add", "-q", "--detach", wt, "FETCH_HEAD")
            changed = [f for f in _git("diff", "--name-only", sha, "HEAD", "--", *paths, cwd=wt).stdout.split() if f]
            if not changed:
                return []
            for f in changed:
                if _git("cat-file", "-e", f"{sha}:{f}", cwd=wt, check=False).returncode == 0:
                    _git("checkout", sha, "--", f, cwd=wt)
                else:
                    _git("rm", "-q", "--", f, cwd=wt)
            _git("-c", "user.name=github-actions[bot]",
                 "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                 "commit", "-q", "-m", "プレビュー・画像を修正依頼の前に戻す（修正が途中で止まったため）", cwd=wt)
            if _git("push", "-q", "origin", "HEAD:main", cwd=wt, check=False).returncode == 0:
                return changed
            print(f"  main への保存に失敗（{attempt}回目）。取り直してやり直します")
        finally:
            _git("worktree", "remove", "--force", wt, check=False)
            shutil.rmtree(wt, ignore_errors=True)
        import time
        time.sleep(attempt * 5)
    raise RuntimeError("プレビュー・画像を main に戻せませんでした")


def _retry_sheet(fn, tries: int = 3) -> bool:
    """シートの書き込みを数回試す。一時的な障害で、画像だけ戻ってシートが途中のまま、にならないように。"""
    import time
    for i in range(1, tries + 1):
        try:
            if fn():
                return True
        except Exception as e:
            print(f"  シート1の書き込みに失敗（{i}回目）: {type(e).__name__}")
        time.sleep(i * 5)
    return False


def cmd_rollback(args):
    """保存できなかった投稿のプレビュー・画像・シート1を、直す前に戻す。"""
    from register_post import get_sheet, update_spreadsheet_row
    snap = _load(SNAPSHOT_FILE) or {}
    if not snap.get("sha"):
        print("直す前の控えが無いので、戻しません")
        return
    done = settled_done(_mine(_tab(_book())), _load_done(), _load(ASK_FILE))
    targets = rollback_targets(sorted(snap["posts"]), done, args.saved == "true")
    if not targets:
        print("戻す投稿なし")
        return
    # 画像とプレビューを先に戻す。戻せなかったら、シートだけ戻すと画像と食い違うので触らない
    changed = _restore_repo(snap["sha"], [slug_of(p) for p in targets])
    print(f"main で戻したファイル: {len(changed)}件")
    now_rows = {r[0]: r for r in get_sheet().get_all_values()[1:] if r}
    rolled = []
    for p in targets:
        before, now = snap["posts"].get(p), now_rows.get(p)
        if not before or not now:
            print(f"  {p}: シート1に行が無いので、シートは触りません")
            continue
        fields = restore_fields(before, now)
        if fields is None:
            print(f"  {p}: ステータスが「修正依頼」ではないので、シートは触りません")
            continue
        if fields and not _retry_sheet(lambda: update_spreadsheet_row(p, **fields)):
            print(f"  ⚠ {p}: 画像とプレビューは戻しましたが、シート1を戻せませんでした（手で確認が必要）")
            continue
        rolled.append(p)
    json.dump(rolled, open(ROLLBACK_FILE, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"直す前に戻した投稿: {len(rolled)}件")


def cmd_fail(_args):
    from line_notify import send_line_message
    tab = _tab(_book())
    items = _mine(tab)
    # Claude の最後の返事をメモに残す（シートは非公開。公開の実行記録には出さない）
    words = ""
    for path in reversed([p for p in os.getenv("EXEC_FILES", "").split() if p]):
        try:
            words = last_words(_load(path))
        except Exception as e:   # 記録が読めなくても、失敗にする処理は必ず続ける
            print(f"  Claude の記録を読めませんでした: {type(e).__name__}")
        if words:
            break
    for x in items:
        _set_state(tab, x["row"], "失敗", "途中で止まりました（" + run_tag() + "）" + (f" Claude: {words}" if words else ""))
    if items:
        rolled = set(_load(ROLLBACK_FILE))
        send_line_message(fail_message(items, rolled_back=all(x["post_datetime"] in rolled for x in items)))
    print(f"失敗にした依頼: {len(items)}件")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    d = sub.add_parser("done"); d.add_argument("--row", type=int, required=True); d.add_argument("--note", required=True)
    a = sub.add_parser("ask"); a.add_argument("--row", type=int, required=True); a.add_argument("--question", required=True)
    sub.add_parser("left")
    sub.add_parser("done-files")
    sub.add_parser("send-asks")
    sub.add_parser("finish")
    r = sub.add_parser("rollback"); r.add_argument("--saved", choices=["true", "false"], required=True)
    sub.add_parser("fail")
    args = p.parse_args()
    {"list": cmd_list, "done": cmd_done, "ask": cmd_ask, "left": cmd_left, "done-files": cmd_done_files, "send-asks": cmd_send_asks,
     "finish": cmd_finish, "rollback": cmd_rollback, "fail": cmd_fail}[args.cmd](args)


if __name__ == "__main__":
    main()
