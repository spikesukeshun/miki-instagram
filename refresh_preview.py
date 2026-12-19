"""登録済みの投稿のプレビューページを、今のコードで作り直す（画像は作り直さない）。

承認ボタンを入れる前に登録した投稿にもボタンを付けたいとき、などに使う。
シートの C（画像）・D（キャプション）・E（ハッシュタグ）からページを作り、
GitHub に上げ直して H（プレビューURL）を書き換える。ステータスは変えない。

    /usr/bin/python3 refresh_preview.py --from 2026/12/21          # その日以降の未投稿分すべて
    /usr/bin/python3 refresh_preview.py "2026/12/21 22:00" ...     # 日時を指定
"""
import argparse
from datetime import datetime

import register_post as rp

SKIP_STATUSES = ("投稿済み",)


def refresh(row: list) -> str:
    post_datetime = row[0].strip()
    filenames = [f.strip() for f in row[2].split(",") if f.strip()]
    if not filenames:
        raise ValueError(f"{post_datetime}: C列に画像がありません")
    version = datetime.now().strftime("%Y%m%d%H%M%S")
    html = rp.generate_preview_html(filenames, row[3], row[4], post_datetime,
                                    ref=rp._get_main_head_sha(), version=version)
    url = rp.upload_html_to_github(html, post_datetime, version=version)
    if not rp._wait_for_pages_update(url.split("?")[0], version):
        print("  ⚠ 4分待っても新しいページが配信されていません。少し時間をおいてから開いてください")
    rp.update_spreadsheet_row(post_datetime, preview_url=rp.sheet_preview_url(url))
    return url   # 合言葉の付かないURL（ログに出してよい）


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("datetimes", nargs="*", help="「2026/12/21 22:00」形式")
    ap.add_argument("--from", dest="since", help="この日（YYYY/MM/DD）以降の未投稿分すべて")
    args = ap.parse_args()
    if not args.datetimes and not args.since:
        ap.error("日時か --from を指定してください")

    rows = rp.get_sheet().get_all_values()[1:]
    targets = []
    for r in rows:
        r = list(r) + [""] * (8 - len(r))
        dt, status = r[0].strip(), r[6].strip()
        if not dt or status in SKIP_STATUSES:
            continue
        if dt in args.datetimes or (args.since and dt[:10] >= args.since):
            targets.append(r)
    missing = set(args.datetimes) - {r[0].strip() for r in targets}
    if missing:
        print(f"⚠ 見つからない（または投稿済みの）日時: {', '.join(sorted(missing))}")
    print(f"作り直すプレビュー: {len(targets)}件（ボタン: {'あり' if rp.approval_enabled() else 'なし（未設定）'}）")
    for r in targets:
        print(f"\n=== {r[0]}")
        print(f"  {refresh(r)}")


if __name__ == "__main__":
    main()
