"""「修正を頼む」に使う鍵の期限が近づいたら、しゅんすけさんの LINE に知らせる（token_reminder.yml から毎週）。

期限の日付は環境変数（リポジトリの変数）EXPIRY_CLAUDE_TOKEN / EXPIRY_DISPATCH_TOKEN に YYYY-MM-DD で置く。
"""
import os
from datetime import date, datetime, timedelta, timezone

WARN_DAYS = 30
KEYS = {
    "EXPIRY_CLAUDE_TOKEN": (
        "Claude の合言葉（CLAUDE_CODE_OAUTH_TOKEN）",
        "Mac の「ターミナル」アプリで claude setup-token → 表示を2行ともコピー →\n"
        "pbpaste | tr -d '[:space:]' | env -u GITHUB_TOKEN gh secret set CLAUDE_CODE_OAUTH_TOKEN --repo spikesukeshun/miki-instagram"),
    "EXPIRY_DISPATCH_TOKEN": (
        "GitHub の合図用の鍵（Apps Script の GITHUB_DISPATCH_TOKEN）",
        "GitHub → Settings → Developer settings → Fine-grained tokens → miki-revise-dispatch →「Regenerate token」→\n"
        "Apps Script の「プロジェクトの設定」→ スクリプト プロパティを編集 → GITHUB_DISPATCH_TOKEN の値を差し替え"),
}


def due_items(env: dict, today: date) -> list:
    """(名前, 残り日数, 手順) の一覧。日付が無い・読めないものは「未設定」として知らせる。"""
    out = []
    for var, (name, how) in KEYS.items():
        raw = (env.get(var) or "").strip()
        try:
            left = (date.fromisoformat(raw) - today).days
        except ValueError:
            out.append((name, None, f"リポジトリの変数 {var} に期限（例 2027-12-20）を入れてください"))
            continue
        if left <= WARN_DAYS:
            out.append((name, left, how))
    return out


def message(items: list) -> str:
    parts = ["🔑 「修正を頼む」の鍵の期限が近づいています\n"]
    for name, left, how in items:
        when = "期限の日付が未設定" if left is None else ("期限切れ" if left < 0 else f"あと{left}日")
        parts.append(f"■ {name}：{when}\n{how}\n")
    parts.append("更新したら、リポジトリの変数の日付も新しい期限に書き換えてください。\n"
                 "切れたままだと「修正を頼む」が動きません（承認・保留ボタンは動きます）。")
    return "\n".join(parts)


def main():
    today = datetime.now(timezone(timedelta(hours=9))).date()
    items = due_items(os.environ, today)
    if not items:
        print("期限の近い鍵はありません")
        return
    from line_notify import send_line_message
    uid = (os.getenv("LINE_USER_ID_SHUNSUKE") or "").strip()
    send_line_message(message(items), user_ids=[uid] if uid else None)
    print(f"お知らせ: {len(items)}件")


if __name__ == "__main__":
    main()
