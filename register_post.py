import os
import glob
import base64
import time
import requests
from datetime import datetime

from load_env import load_from_zshrc
from sheet_client import open_sheet
load_from_zshrc()

SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
GITHUB_OWNER = "spikesukeshun"
GITHUB_REPO = "miki-instagram"
GENERATED_DIR = "generated"
GITHUB_PAGES_URL = f"https://{GITHUB_OWNER}.github.io/{GITHUB_REPO}"
RAW_ROOT = f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}"
RAW_BASE = f"{RAW_ROOT}/main"

# プレビューの「承認する」「保留にする」ボタン（apps_script/approval.gs）。
# URL は公開しても困らないが、合言葉（APPROVAL_KEY）は秘密。ページには埋め込まず、
# シートH列のURLの # 以降にだけ付ける（# 以降はサーバーに送られない）。
# どちらかが未設定なら、ボタンは出さずに従来どおりのページを作る。
APPROVAL_WEBAPP_URL = os.getenv("APPROVAL_WEBAPP_URL", "").strip()
APPROVAL_KEY = os.getenv("APPROVAL_KEY", "").strip()


def approval_enabled() -> bool:
    return bool(APPROVAL_WEBAPP_URL and APPROVAL_KEY)


def sheet_preview_url(preview_url: str) -> str:
    """シートH列に書くURL。ボタンが使えるときだけ、合言葉を # の後ろに付ける。
    ⚠ この戻り値はログに出さないこと（合言葉が入る）"""
    if not approval_enabled():
        return preview_url
    return f"{preview_url}#k={APPROVAL_KEY}"


def get_sheet():
    return open_sheet(SPREADSHEET_ID)


def _get_github_token() -> str:
    """GITHUB_TOKEN を環境変数から取得。未設定の場合はgit remoteのURLから抽出"""
    token = os.getenv("GITHUB_TOKEN")
    if token:
        return token
    try:
        import subprocess
        remote = subprocess.check_output(
            ["git", "remote", "get-url", "origin"], text=True
        ).strip()
        # https://user:TOKEN@github.com/... 形式
        import re
        m = re.search(r"https://[^:]+:([^@]+)@github\.com", remote)
        if m:
            return m.group(1)
    except Exception:
        pass
    return ""


def _github_headers():
    return {"Authorization": f"token {_get_github_token()}"}


def upload_path_to_github(filepath: str, repo_path: str, message: str = "") -> str:
    """ファイルをリポジトリ内の任意のパスにアップロードして repo_path を返す。

    generated/ 以外（GitHub Pages 用の docs/ など）へ置きたいときに使う。
    """
    filename = os.path.basename(filepath)
    with open(filepath, "rb") as f:
        content = base64.b64encode(f.read()).decode()

    api_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents/{repo_path}"
    headers = _github_headers()

    res = requests.get(api_url, headers=headers)
    sha = res.json().get("sha") if res.status_code == 200 else None

    payload = {"message": message or f"ファイル追加: {filename}", "content": content}
    if sha:
        payload["sha"] = sha

    res = requests.put(api_url, headers=headers, json=payload)
    if res.status_code not in (200, 201):
        raise Exception(f"GitHubアップロード失敗: {res.json()}")

    print(f"  アップロード完了: {repo_path}")
    return repo_path


def upload_to_github(filepath: str, subfolder: str = "") -> str:
    """ファイルをGitHubリポジトリにアップロードして相対パス（subfolder/filename）を返す"""
    filename = os.path.basename(filepath)
    path = f"{GENERATED_DIR}/{subfolder}/{filename}" if subfolder else f"{GENERATED_DIR}/{filename}"
    upload_path_to_github(filepath, path, message=f"画像追加: {filename}")
    # サブフォルダがある場合は "slug/filename" 形式で返す（post_scheduler で正しいURLを組み立てるため）
    return f"{subfolder}/{filename}" if subfolder else filename


def delete_path_from_github(repo_path: str, message: str = "") -> bool:
    """リポジトリ内の1ファイルを削除する。失敗してもログのみで例外は投げない。"""
    api_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents/{repo_path}"
    headers = _github_headers()
    try:
        res = requests.get(api_url, headers=headers, timeout=10)
        if res.status_code == 404:
            print(f"  削除スキップ（既に存在しない）: {repo_path}")
            return False
        if res.status_code != 200:
            print(f"  削除前のGET失敗: {res.status_code} {res.text[:200]}")
            return False
        sha = res.json().get("sha")
        payload = {"message": message or f"削除: {repo_path}", "sha": sha}
        res = requests.delete(api_url, headers=headers, json=payload, timeout=10)
        if res.status_code in (200, 204):
            print(f"  削除しました: {repo_path}")
            return True
        print(f"  削除失敗: {res.status_code} {res.text[:200]}")
        return False
    except Exception as e:
        print(f"  削除でエラー（{repo_path}）: {e}")
        return False


def list_github_folder(slug: str) -> list:
    """generated/{slug}/ 配下のファイル一覧を返す。各要素は {'path': str, 'sha': str}"""
    api_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents/{GENERATED_DIR}/{slug}"
    res = requests.get(api_url, headers=_github_headers(), timeout=15)
    if res.status_code == 404:
        print(f"  [list_github_folder] {slug}: フォルダなし (404)")
        return []
    if res.status_code != 200:
        raise Exception(
            f"GitHub一覧取得失敗 ({slug}): HTTP {res.status_code} "
            f"rate_limit_remaining={res.headers.get('X-RateLimit-Remaining','?')} "
            f"body={res.text[:300]}"
        )
    items = res.json()
    if isinstance(items, dict):
        # エラーレスポンスがdictで返ることがある (message フィールドあり)
        raise Exception(f"GitHub一覧取得で予期しないレスポンス ({slug}): {items}")
    return [{"path": item["path"], "sha": item["sha"]} for item in items if item["type"] == "file"]


def delete_post_folder_from_github(slug: str) -> int:
    """generated/{slug}/ をGitHubから削除する。削除したファイル数を返す"""
    if not slug:
        return 0
    items = list_github_folder(slug)
    if not items:
        return 0

    headers = _github_headers()
    deleted = 0
    for item in items:
        api_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents/{item['path']}"
        payload = {"message": f"投稿済み画像削除: {item['path']}", "sha": item["sha"]}
        res = requests.delete(api_url, headers=headers, json=payload)
        if res.status_code in (200, 204):
            deleted += 1
        else:
            print(f"  削除失敗 ({item['path']}): {res.status_code} {res.text[:150]}")
    return deleted


def _get_main_head_sha() -> str:
    """main の最新コミットSHAを返す。取れなければ空文字。

    プレビューの画像URLをコミットSHAで固定するために使う。raw.githubusercontent.com は
    クエリ文字列を無視して最大5分キャッシュするため、/main/ のURLに ?t= を付けても
    直した直後は古い画像が返る（2026-10-23 実測）。SHA入りのURLは毎回新しいURLになる。
    """
    api_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/commits/main"
    try:
        res = requests.get(api_url, headers=_github_headers(), timeout=10)
        if res.status_code == 200:
            return res.json().get("sha", "")
        print(f"  mainのSHA取得失敗: {res.status_code}")
    except Exception as e:
        print(f"  mainのSHA取得でエラー: {e}")
    return ""


def _wait_for_pages_update(page_url: str, version: str, timeout: int = 240) -> bool:
    """GitHub Pages が新しいプレビューを配信し始めるまで待つ。

    デプロイ完了前に開くと古いページがブラウザに10分キャッシュされる
    （GitHub Pages は Cache-Control: max-age=600 固定で変えられない）。
    URLを知らせる前に、新しい版が配信されていることを確かめる。
    """
    marker = f'<meta name="preview-version" content="{version}">'
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            res = requests.get(page_url, headers={"Cache-Control": "no-cache"}, timeout=10)
            if res.status_code == 200 and marker in res.text:
                return True
        except Exception:
            pass
        time.sleep(10)
    return False


def setup_github_pages():
    """GitHub Pagesを有効化する（初回のみ、以降はスキップ）"""
    api_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/pages"
    headers = {**_github_headers(), "Accept": "application/vnd.github+json"}

    res = requests.get(api_url, headers=headers)
    if res.status_code == 200:
        return  # 既に有効化済み

    payload = {"source": {"branch": "main", "path": "/docs"}}
    res = requests.post(api_url, headers=headers, json=payload)
    if res.status_code == 201:
        print("  GitHub Pagesを有効化しました")
    elif res.status_code == 409:
        pass  # 既に有効化済み
    else:
        print(f"  GitHub Pages設定スキップ: {res.status_code}")


def generate_preview_html(filenames: list, caption: str, hashtags: str, post_datetime: str, subfolder: str = "",
                          ref: str = "", version: str = "", approval_url: str = None) -> str:
    """スマホで見やすいプレビューHTMLを生成して文字列で返す（Instagramの投稿に近い見た目）

    画像は横にスワイプ、キャプションは最初の数行だけ見せて「続きを読む」で開く。
    ref: 画像URLに使うコミットSHA。指定すると修正のたびに画像URLが変わり、キャッシュが残らない
    version: ページに埋め込む版。_wait_for_pages_update() が配信を確かめるのに使う
    approval_url: 承認ボタンの送り先。None なら環境変数、空文字ならボタンを出さない
    """
    import html as _html
    if approval_url is None:
        approval_url = APPROVAL_WEBAPP_URL if approval_enabled() else ""
    approval_html = _approval_bar_html(approval_url, _slug_from_datetime(post_datetime)) if approval_url else ""
    generated_at = datetime.now().strftime("%Y/%m/%d %H:%M")
    when = post_datetime
    try:
        d = datetime.strptime(post_datetime, "%Y/%m/%d %H:%M")
        when = f"{d.month}/{d.day}（{'月火水木金土日'[d.weekday()]}）{d.strftime('%H:%M')}"
    except ValueError:
        pass

    slides_html = ""
    dots_html = ""
    n = len(filenames)
    for i, filename in enumerate(filenames, 1):
        # filename が "slug/carousel_01.jpg" 形式の場合はそのまま使う
        # 旧形式（plain filename）の場合は subfolder を付与
        if "/" in filename:
            path = f"{GENERATED_DIR}/{filename}"
        elif subfolder:
            path = f"{GENERATED_DIR}/{subfolder}/{filename}"
        else:
            path = f"{GENERATED_DIR}/{filename}"
        if ref:
            img_url = f"{RAW_ROOT}/{ref}/{path}"
        else:
            img_url = f"{RAW_BASE}/{path}?t={datetime.now().strftime('%Y%m%d%H%M%S')}"
        slides_html += f"""
            <div class="slide"><img src="{img_url}" alt="スライド{i}" {'' if i <= 2 else 'loading="lazy"'}></div>"""
        dots_html += f'<button class="dot{" on" if i == 1 else ""}" aria-label="{i}枚目"></button>'

    caption_html = _html.escape(caption).replace("\n", "<br>")
    hashtags_html = _html.escape(hashtags)
    approve_box = (
        '<p>内容を確認したら、画面の下の「承認する」を押してください。<br>直してほしい所があるときは「修正を頼む」に書いて送ってください。<br>直し終わるとLINEでお知らせします。</p>'
        if approval_url else
        '<p>内容を確認したら、スプレッドシートのステータス欄を<br><b>「承認済み」</b>に変えてください。</p>')

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
    <meta http-equiv="Cache-Control" content="no-cache">
    <meta name="preview-version" content="{version}">
    <!-- 投稿前のプレビュー。GitHub Pages 上で誰でも開けるので検索結果には出さない。
         ⚠ robots.txt では防げない（プロジェクトページはサブパス配信のため）。 -->
    <meta name="robots" content="noindex, nofollow">
    <meta name="theme-color" content="#FFFFFF">
    <title>{when} の投稿プレビュー - MIKI</title>
    <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        html {{ -webkit-text-size-adjust: 100%; }}
        body {{
            background: #FFFFFF;
            font-family: -apple-system, 'Hiragino Sans', 'Hiragino Kaku Gothic ProN', sans-serif;
            color: #262626;
            max-width: 480px;
            margin: 0 auto;
            padding-bottom: calc({150 if approval_url else 40}px + env(safe-area-inset-bottom));
        }}
        .top {{
            position: sticky; top: 0; z-index: 5;
            background: rgba(255,255,255,0.96);
            -webkit-backdrop-filter: blur(8px); backdrop-filter: blur(8px);
            border-bottom: 1px solid #EFEFEF;
            padding: calc(10px + env(safe-area-inset-top)) 16px 10px;
            display: flex; align-items: center; gap: 10px;
        }}
        .avatar {{
            width: 34px; height: 34px; border-radius: 50%; flex: none;
            background: linear-gradient(135deg, #E8A0B4, #C9A96E);
            color: #fff; font-size: 9.5px; font-weight: bold; letter-spacing: 0.02em;
            display: flex; align-items: center; justify-content: center;
        }}
        .top .who {{ font-size: 14px; font-weight: bold; line-height: 1.3; }}
        .top .when {{ font-size: 12px; color: #8E8E8E; }}
        .top .badge {{
            margin-left: auto; font-size: 11px; color: #C9607A;
            border: 1px solid #F0C6D2; border-radius: 999px; padding: 3px 10px; white-space: nowrap;
        }}
        .carousel {{ position: relative; background: #FAFAFA; }}
        .track {{
            display: flex; overflow-x: auto; scroll-snap-type: x mandatory;
            -webkit-overflow-scrolling: touch; scrollbar-width: none;
        }}
        .track::-webkit-scrollbar {{ display: none; }}
        .slide {{ flex: 0 0 100%; scroll-snap-align: center; aspect-ratio: 4 / 5; }}
        .slide img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
        .count {{
            position: absolute; top: 12px; right: 12px;
            background: rgba(0,0,0,0.6); color: #fff; font-size: 12px;
            padding: 4px 10px; border-radius: 999px; pointer-events: none;
        }}
        .dots {{ display: flex; justify-content: center; gap: 5px; padding: 12px 0 4px; }}
        .dot {{ width: 7px; height: 7px; border-radius: 50%; border: none; background: #DBDBDB; padding: 0; }}
        .dot.on {{ background: #C9607A; }}
        .hint {{ text-align: center; font-size: 11px; color: #A8A8A8; padding-bottom: 6px; }}
        .body {{ padding: 6px 16px 0; font-size: 14px; line-height: 1.75; }}
        .caption {{ overflow: hidden; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 5; }}
        .caption.open {{ display: block; }}
        .more {{
            background: none; border: none; color: #8E8E8E; font-size: 14px;
            padding: 6px 0 2px; font-family: inherit;
        }}
        .tags {{ color: #00376B; font-size: 13px; line-height: 1.7; margin-top: 10px; word-break: break-all; }}
        .note {{
            margin: 18px 16px 0; padding: 12px 14px; border-radius: 12px;
            background: #FFF4F7; font-size: 12.5px; line-height: 1.7; color: #6B5360;
        }}
        .footer {{ text-align: center; font-size: 11px; color: #B0B0B0; margin-top: 16px; }}
    </style>
</head>
<body>
    <div class="top">
        <div class="avatar">MIKI</div>
        <div>
            <div class="who">投稿プレビュー</div>
            <div class="when">{when} に投稿予定</div>
        </div>
        <div class="badge">全{n}枚</div>
    </div>

    <div class="carousel">
        <div class="track" id="track">{slides_html}
        </div>
        <div class="count" id="count">1 / {n}</div>
    </div>
    <div class="dots" id="dots">{dots_html}</div>
    <div class="hint">← 横にスワイプして次の画像へ →</div>

    <div class="body">
        <div class="caption" id="caption">{caption_html}</div>
        <button class="more" id="more">続きを読む</button>
        <div class="tags">{hashtags_html}</div>
    </div>

    <div class="note approve-box">{approve_box}</div>

    <div class="footer">プレビュー作成: {generated_at}</div>

    <script>
    (function () {{
        var track = document.getElementById("track");
        var count = document.getElementById("count");
        var dots = document.querySelectorAll("#dots .dot");
        var n = dots.length;
        function index() {{ return Math.round(track.scrollLeft / track.clientWidth); }}
        track.addEventListener("scroll", function () {{
            var i = Math.min(n - 1, Math.max(0, index()));
            count.textContent = (i + 1) + " / " + n;
            for (var k = 0; k < n; k++) dots[k].classList.toggle("on", k === i);
        }}, {{ passive: true }});
        for (var k = 0; k < n; k++) (function (k) {{
            dots[k].onclick = function () {{ track.scrollTo({{ left: k * track.clientWidth, behavior: "smooth" }}); }};
        }})(k);
        var cap = document.getElementById("caption");
        var more = document.getElementById("more");
        if (cap.scrollHeight <= cap.clientHeight + 2) more.style.display = "none";
        more.onclick = function () {{
            var open = cap.classList.toggle("open");
            more.textContent = open ? "閉じる" : "続きを読む";
        }};
    }})();
    </script>
{approval_html}
</body>
</html>"""


def _approval_bar_html(approval_url: str, slug: str) -> str:
    """画面の下に付いてくる「修正を頼む」「保留にする」「承認する」ボタン。

    「修正を頼む」は指示の文を Apps Script に送る。Apps Script が「修正依頼」タブに残し、
    GitHub Actions（revise.yml）で Claude Code が直して、終わったら LINE で知らせる。

    合言葉はページに書かず、URLの #k=... から読む（一度開けばこの端末に覚える）。
    合言葉が無い端末では、バーを出さない（見るだけのページになる）。
    """
    import json as _json
    cfg = _json.dumps({"url": approval_url, "slug": slug})
    return """
    <style>
        .approval-bar { position: fixed; left: 0; right: 0; bottom: 0; z-index: 10;
            background: rgba(255,255,255,0.97); border-top: 1px solid #F0D9E0;
            box-shadow: 0 -4px 16px rgba(120,80,90,0.12);
            padding: 10px 16px calc(10px + env(safe-area-inset-bottom)); display: none; }
        .approval-bar .inner { max-width: 480px; margin: 0 auto; }
        .approval-bar .status { font-size: 12px; text-align: center; margin-bottom: 8px; color: #6B5360; }
        .approval-bar .status b { color: #3D1F2D; }
        .approval-bar .buttons { display: flex; gap: 10px; }
        .approval-bar button { flex: 1; border: none; border-radius: 999px; padding: 13px 0;
            font-size: 15px; font-weight: bold; font-family: inherit; cursor: pointer; }
        .approval-bar .approve { background: #C9607A; color: #fff; }
        .approval-bar .hold { background: #F3ECE6; color: #6B5360; }
        .approval-bar button:disabled { opacity: 0.4; cursor: default; }
        .approval-bar .revise { background: #fff; color: #8A4B5E; border: 1.5px solid #E2C2CC; }
        .approval-bar .buttons button { font-size: 14px; }
        .revise-box { display: none; }
        .revise-box textarea { width: 100%; box-sizing: border-box; min-height: 96px; resize: vertical;
            border: 1px solid #E2C2CC; border-radius: 12px; padding: 10px 12px; font-size: 16px;
            font-family: inherit; color: #3D1F2D; margin-bottom: 4px; }
        .revise-box .count { font-size: 11px; color: #9B8590; text-align: right; margin-bottom: 8px; }
        .revise-box .send { background: #8A4B5E; color: #fff; }
    </style>
    <div class="approval-bar" id="approval-bar">
        <div class="inner">
            <div class="status" id="approval-status">ステータスを確認しています…</div>
            <div class="buttons" id="main-buttons">
                <button class="revise" id="btn-revise" disabled>修正を頼む</button>
                <button class="hold" id="btn-hold" disabled>保留にする</button>
                <button class="approve" id="btn-approve" disabled>承認する</button>
            </div>
            <div class="revise-box" id="revise-box">
                <textarea id="revise-text" maxlength="1000"
                    placeholder="直してほしいことを書いてください（例：2枚目のタイトルを「〜」に変えて）"></textarea>
                <div class="count" id="revise-count">0 / 1000</div>
                <div class="buttons">
                    <button class="hold" id="btn-revise-cancel">やめる</button>
                    <button class="send" id="btn-revise-send">送る</button>
                </div>
            </div>
        </div>
    </div>
    <script>
    (function () {
        var CFG = """ + cfg + """;
        var STORE = "miki-approval-key";
        var m = location.hash.match(/k=([^&]+)/);
        var key = m ? decodeURIComponent(m[1]) : "";
        try {
            if (key) localStorage.setItem(STORE, key); else key = localStorage.getItem(STORE) || "";
        } catch (e) {}
        if (!key) return;
        var bar = document.getElementById("approval-bar");
        var msg = document.getElementById("approval-status");
        var ok = document.getElementById("btn-approve");
        var hold = document.getElementById("btn-hold");
        var rev = document.getElementById("btn-revise");
        var box = document.getElementById("revise-box");
        var mainBtns = document.getElementById("main-buttons");
        var txt = document.getElementById("revise-text");
        var count = document.getElementById("revise-count");
        var CHANGEABLE = ["確認待ち", "承認済み", "保留", "修正依頼", "修正済み（確認待ち）"];
        bar.style.display = "block";

        function show(status, note) {
            var can = CHANGEABLE.indexOf(status) >= 0;
            // シートの文字はそのまま文字として出す（HTMLとして読まない）
            msg.textContent = "いまのステータス：";
            var b = document.createElement("b");
            b.textContent = status || "不明";
            msg.appendChild(b);
            if (note) msg.appendChild(document.createTextNode("　" + note));
            // 直している間に承認すると、直す前の内容が投稿されうるので押せなくする
            ok.disabled = !can || status === "承認済み" || status === "修正依頼";
            hold.disabled = !can || status === "保留";
            rev.disabled = !can;
        }
        // 合言葉をURLに載せないため、読むときも POST（action なし＝読むだけ）
        function call(params) {
            params.slug = CFG.slug; params.key = key;
            return fetch(CFG.url, { method: "POST", body: new URLSearchParams(params) })
                .then(function (r) { return r.json(); });
        }
        function openBox(open) {
            box.style.display = open ? "block" : "none";
            mainBtns.style.display = open ? "none" : "flex";
            if (open) txt.focus();
        }
        function send(action, label, extra) {
            ok.disabled = hold.disabled = rev.disabled = true;
            msg.textContent = label + "しています…";
            var params = { action: action };
            if (extra) for (var k in extra) params[k] = extra[k];
            call(params).then(function (res) {
                if (res.ok) show(res.status, res.note ? "（" + res.note + "）" : "（シートに反映しました）");
                else show(res.status, "※" + res.error);
            }).catch(function () { show("", "※通信できませんでした。少し待ってからもう一度押してください"); });
        }
        ok.onclick = function () {
            if (confirm("承認すると、予定の日時に自動で投稿されます。承認してよいですか？")) send("approve", "承認");
        };
        hold.onclick = function () { send("hold", "保留に"); };
        rev.onclick = function () { openBox(true); };
        document.getElementById("btn-revise-cancel").onclick = function () { openBox(false); };
        txt.oninput = function () { count.textContent = txt.value.length + " / 1000"; };
        document.getElementById("btn-revise-send").onclick = function () {
            var t = txt.value.trim();
            if (!t) { txt.focus(); return; }
            if (!confirm("この内容で修正を頼みますか？\\n直し終わるまで、この投稿は「修正依頼」になります。")) return;
            openBox(false);
            send("revise", "修正を頼んで", { text: t });
            txt.value = ""; count.textContent = "0 / 1000";
        };
        call({}).then(function (res) {
            if (res.ok) show(res.status);
            else { msg.textContent = "※" + res.error; }
        }).catch(function () { msg.textContent = "※ステータスを読めませんでした"; });
    })();
    </script>"""


def upload_html_to_github(html_content: str, post_datetime: str = "", version: str = "") -> str:
    """HTMLをdocs/{slug}/index.htmlとしてGitHubにアップロードして一意のURLを返す

    version を渡すと URL に ?v= を付ける。修正のたびにURLが変わるので、
    スマホのブラウザに残った古いページ（最大10分）が表示されない。
    """
    # 投稿日時からスラッグ生成（例: 2026/04/08 21:00 → 2026-04-08-2100）
    if post_datetime:
        slug = _slug_from_datetime(post_datetime)
    else:
        slug = datetime.now().strftime("%Y-%m-%d-%H%M")

    content_b64 = base64.b64encode(html_content.encode("utf-8")).decode()
    html_path = f"docs/{slug}/index.html"

    api_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/contents/{html_path}"
    headers = _github_headers()

    res = requests.get(api_url, headers=headers)
    sha = res.json().get("sha") if res.status_code == 200 else None

    payload = {"message": f"プレビューページ追加: {slug}", "content": content_b64}
    if sha:
        payload["sha"] = sha

    res = requests.put(api_url, headers=headers, json=payload)
    if res.status_code not in (200, 201):
        raise Exception(f"HTMLアップロード失敗: {res.json()}")

    preview_url = f"{GITHUB_PAGES_URL}/{slug}/"
    if version:
        preview_url += f"?v={version}"
    print(f"  プレビューページをアップロード完了")
    return preview_url


def _slug_from_datetime(post_datetime: str) -> str:
    """投稿日時文字列（例: '2026/04/14 21:00'）から slug（'2026-04-14-2100'）を生成"""
    return post_datetime.replace("/", "-").replace(" ", "-").replace(":", "")


def delete_preview_from_github(post_datetime: str) -> bool:
    """投稿成功後に docs/{slug}/index.html を GitHub から削除する。
    失敗してもログのみで例外は投げない（投稿成功フローを阻害しないため）。"""
    slug = _slug_from_datetime(post_datetime)
    return delete_path_from_github(f"docs/{slug}/index.html",
                                   message=f"プレビューページ削除: {slug}")


# シートは A〜H の8列のみで運用する（2026-07-11 に I列以降＝修正指示・seed・
# alt_text を廃止）。alt_text は content.json 側だけで管理し、seed は
# create_post.py のログから cleanup_backgrounds.py に渡す。
# ここを 8 より広げると、シートに不要な列・文章が復活するので変更しないこと。
SHEET_LAST_COL = "H"
SHEET_NUM_COLS = 8


def _col_letter(n: int) -> str:
    """1→A, 26→Z, 27→AA"""
    s = ""
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _clear_extra_columns(sheet, row_num: int):
    """A〜H より右（I列以降）に残っている値を消す。
    過去に seed / alt_text を書き込んでいた頃のデータを掃除するためのもので、
    8列運用に戻したあとも行を触るたびに自動で片付く。"""
    try:
        width = sheet.col_count
        if width <= SHEET_NUM_COLS:
            return
        sheet.batch_clear([f"I{row_num}:{_col_letter(width)}{row_num}"])
    except Exception as e:
        print(f"  I列以降のクリアをスキップ: {e}")


# 行の高さの既定値。手本にする行の高さが取れなかったときだけ使う
DEFAULT_ROW_HEIGHT = 21


def _match_neighbor_row_format(sheet, row_num: int):
    """書き込んだ行の書式と高さを、隣の行（基本は1つ上）に揃える。

    キャプションのような長い文章を書き込むと、Google スプレッドシートが行の高さを
    自動で広げることがあり、最新の行だけ太くなっていた（2026-10-24 指摘・実測で
    他の行21px／新しい行26px）。書き込みのたびに隣の行の書式（折り返し・揃え）と
    高さをコピーして固定する。失敗しても書き込み自体は止めない。
    """
    try:
        ref = row_num - 1 if row_num > 2 else row_num + 1  # 1行目は見出しなので手本にしない
        res = sheet.client.request(
            "get",
            f"https://sheets.googleapis.com/v4/spreadsheets/{sheet.spreadsheet_id}",
            params={
                "ranges": f"'{sheet.title}'!A{ref}:A{ref}",
                "includeGridData": "true",
                "fields": "sheets(data(rowMetadata(pixelSize)))",
            },
        ).json()
        try:
            height = res["sheets"][0]["data"][0]["rowMetadata"][0]["pixelSize"]
        except (KeyError, IndexError):
            height = DEFAULT_ROW_HEIGHT

        sheet_id = sheet.id
        sheet.client.batch_update(sheet.spreadsheet_id, {"requests": [
            {"copyPaste": {
                "source": {"sheetId": sheet_id, "startRowIndex": ref - 1, "endRowIndex": ref,
                           "startColumnIndex": 0, "endColumnIndex": SHEET_NUM_COLS},
                "destination": {"sheetId": sheet_id, "startRowIndex": row_num - 1, "endRowIndex": row_num,
                                "startColumnIndex": 0, "endColumnIndex": SHEET_NUM_COLS},
                "pasteType": "PASTE_FORMAT",
            }},
            {"updateDimensionProperties": {
                "range": {"sheetId": sheet_id, "dimension": "ROWS",
                          "startIndex": row_num - 1, "endIndex": row_num},
                "properties": {"pixelSize": height},
                "fields": "pixelSize",
            }},
        ]})
    except Exception as e:
        print(f"  行の高さ・書式の調整をスキップ: {e}")


def update_spreadsheet_row(post_datetime: str, **fields) -> bool:
    """指定した投稿日時の行を部分的にバッチ更新する。
    update_cell() の連続呼び出しはAPIレート制限で失敗するため、
    スプレッドシートの部分更新は必ずこの関数を使うこと。

    fields キー: filename / status / preview_url / caption / hashtags / memo
    """
    col_map = {
        "filename": 3,     # C
        "caption": 4,      # D
        "hashtags": 5,     # E
        "memo": 6,         # F
        "status": 7,       # G
        "preview_url": 8,  # H
    }
    sheet = get_sheet()
    rows = sheet.get_all_values()
    for i, r in enumerate(rows[1:], start=2):
        if r and r[0] == post_datetime:
            row_data = list(r) + [""] * max(0, 8 - len(r))
            for key, val in fields.items():
                col_idx = col_map.get(key)
                if col_idx:
                    row_data[col_idx - 1] = val
            sheet.update(f"A{i}:{SHEET_LAST_COL}{i}", [row_data[:SHEET_NUM_COLS]])
            _clear_extra_columns(sheet, i)
            _match_neighbor_row_format(sheet, i)
            print(f"スプレッドシート更新完了（行{i}）: {', '.join(f'{k}={repr(str(v).split(chr(35))[0])[:30]}' for k, v in fields.items())}")
            return True
    print(f"警告: {post_datetime} の行が見つかりません")
    return False


def register(
    post_datetime: str,
    menu_type: str,
    caption: str,
    hashtags: str,
    memo: str = "",
):
    """generatedフォルダの画像をGitHubにアップロードしてスプレッドシートに登録"""

    # generatedフォルダの画像を取得
    files = sorted(glob.glob(os.path.join(GENERATED_DIR, "carousel_*.jpg")))
    if not files:
        print("generated/ フォルダに画像が見つかりません")
        return

    # 投稿日時からスラッグ生成（例: 2026/04/14 21:00 → 2026-04-14-2100）
    slug = _slug_from_datetime(post_datetime)

    # 画像をGitHubにアップロード（投稿ごとのサブフォルダに保存）
    filenames = []
    print(f"\n{len(files)}枚をGitHubにアップロード中...")
    for filepath in files:
        filename = upload_to_github(filepath, subfolder=slug)
        filenames.append(filename)

    # GitHub Pages設定（初回のみ有効化）
    setup_github_pages()

    # プレビューHTMLを生成してアップロード
    print("  プレビューページを生成中...")
    version = datetime.now().strftime("%Y%m%d%H%M%S")
    html = generate_preview_html(filenames, caption, hashtags, post_datetime, subfolder=slug,
                                 ref=_get_main_head_sha(), version=version)
    preview_url = upload_html_to_github(html, post_datetime, version=version)
    print("  GitHub Pages の反映を待っています（通常1〜2分）...")
    if not _wait_for_pages_update(preview_url.split("?")[0], version):
        print("  ⚠ 4分待っても新しいプレビューが配信されていません。少し時間をおいてから開いてください")

    # スプレッドシートに登録（同じ日時の行があれば上書き、なければ追加）
    # 列: A=投稿日時 B=メニュー C=ファイル D=キャプション E=ハッシュタグ F=メモ G=ステータス H=プレビューURL
    # I列以降は使わない（2026-07-11 廃止）。列を増やさないこと。
    sheet = get_sheet()
    files_str = ",".join(filenames)
    # 修正依頼を GitHub Actions で直している間は「修正依頼」のまま書く（revise.yml が REGISTER_STATUS を渡す）。
    # 直し終わって保存できてから revise_job.py finish が「修正済み（確認待ち）」にする
    status = os.getenv("REGISTER_STATUS") or "確認待ち"
    row = [post_datetime, menu_type, files_str, caption, hashtags, memo,
           status, sheet_preview_url(preview_url)]

    all_values = sheet.get_all_values()
    target_row_num = None
    for i, r in enumerate(all_values[1:], start=2):  # ヘッダー行スキップ
        if r and r[0] == post_datetime:
            target_row_num = i
            break

    if target_row_num:
        sheet.update(f"A{target_row_num}:{SHEET_LAST_COL}{target_row_num}", [row])
        _clear_extra_columns(sheet, target_row_num)
        _match_neighbor_row_format(sheet, target_row_num)
        print(f"\nスプレッドシートを上書き更新しました（行{target_row_num}）！")
    else:
        # append_row をそのまま使うと、Sheets API がデータ範囲の右端を誤検出して
        # A列ではなく右端の列から書き込むことがある（2026-08 に実際に発生。
        # A列が空の行になり post_scheduler.py から見えず、投稿されないまま埋もれた）。
        # 追記位置を自分で決めて A〜H に明示的に書き込む。
        # len(all_values) をそのまま使うと、末尾に空行が残っているシートで
        # 間に空行を挟んでしまう。A列に値がある最後の行の次に置く。
        last_used = max(
            (i for i, r in enumerate(all_values, start=1) if r and r[0].strip()),
            default=1,
        )
        new_row_num = last_used + 1
        sheet.update(f"A{new_row_num}:{SHEET_LAST_COL}{new_row_num}", [row])
        _clear_extra_columns(sheet, new_row_num)
        _match_neighbor_row_format(sheet, new_row_num)
        print(f"\nスプレッドシートに新規登録しました（行{new_row_num}）！")

    print(f"\nスプレッドシートに登録完了！")
    print(f"  投稿日時: {post_datetime}")
    print(f"  画像: {len(filenames)}枚")
    print(f"  ステータス: {status}")
    print(f"\n📱 MIKIさんへのプレビューURL:")
    print(f"  {preview_url}")
    print(f"\nMIKIさんが確認後、スプレッドシートのステータスを「承認済み」に変更するとGOです！")


if __name__ == "__main__":
    register(
        post_datetime="2026/04/07 21:00",
        menu_type="ブライダルエステ",
        caption="""MIKIです。

なぜブライダルエステを始めたのか、
今日は少し自分語りさせてください😊

美容学校でトータルビューティを学んだことが
私のすべての原点です。

ヘア・メイク・ネイル、そしてエステ。
女性の美しさを多角的に捉える視点を養う中で、

土台となる肌や体、メンタルを整えることが
全ての美しさの根幹である。

という確信を持ちました。

「エステが初めてで何もわからない」
「いつから始めればいいかわからない」
「ブライダルエステを検索してもたくさんありすぎてわからない」
「料金が不明確で勧誘が不安」

そんな小さな不安や迷いを
一番最初に打ち明けてもらえる存在でいたい。

私自身が一人の花嫁になった時、
現実は想像以上に大変なものでした。

溢れる情報の中で、
肌や体の悩み、そして尽きない不安に
私自身も深く迷いました。

ブライダルエステは単に外見を整えるだけの場所ではなく、
プロとして確かな技術を提供するのはもちろん、
花嫁様が抱える小さな不安や迷いに寄り添い、
一番の理解者として、支える存在でありたいと思いました。

これまで多くの花嫁様を施術させていただく中で、
お体や肌が変わっていくと自信に満ちた笑顔になっていく姿を拝見してきました。

その瞬間に立ち会えることが今の私の最大の喜びです。

結婚式が終わって、ライフステージが変わっても、
「またMIKIに会いたいな」と
ふと思い出してもらえたら嬉しいです。

美容と健康に興味がある。
素直に自分と向き合える。
ダイエットがなかなか続かない😂

そんな花嫁様、ぜひ一度会いに来てください🌸

---

MIKI指名 Instagram限定20%OFF（VIPコースのみ）
※ギフトチケット・ペアコースは対象外です

ご予約・ご相談はプロフィールのDMから
お気軽にどうぞ💌""",
        hashtags="#ブライダルエステ #ブライダルエステ東京 #ブライダルエステ体験 #プレ花嫁2026 #大人花嫁 #東京花嫁 #六本木エステ",
        memo="ブライダルエステを始めたきっかけ",
    )
