"""素材の台帳（スプレッドシートの「素材」タブ）を、Drive と投稿の記録から作る。

一覧ページの「素材」タブ（docs/posts/materials.js）は、この台帳を approval.gs 経由で読む。
お客様の写真が入るので、縮小画像は公開リポジトリにも GitHub Pages にも置かず、台帳の中だけに持つ。

    python materials.py                          # Drive の増減と、content_*.json の使用記録を反映
    python materials.py --extra "<フォルダ>" ...  # ほかのフォルダに残る content*.json も使用記録に足す

列: A=ファイルID B=名前 C=フォルダ D=追加日 E=動画の長さ F=使った投稿(JSON) G=使用NG H=縮小画像(base64)
G列は一覧ページから変えるもの。ここでは新しい行を足すとき以外は触らない。
"""
import argparse
import base64
import glob
import io
import json
import os
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import gspread

import drive_manager
from sheet_client import _with_retry, open_book

TAB = "素材"
HEADER = ["ファイルID", "名前", "フォルダ", "追加日", "長さ", "使った投稿", "使用NG", "縮小画像"]
VIDEO = "video"
VIDEO_FOLDER = "動画"
NG = "NG"
THUMB_SIDE = 220        # 縮小画像の短い辺
CELL_MAX = 50000        # シートの1セルに入る文字数の上限
FILE_FIELDS = "id,name,mimeType,createdTime,md5Checksum,thumbnailLink,videoMediaMetadata"


def nfc(name: str) -> str:
    return unicodedata.normalize("NFC", name)


# ---------- 投稿の記録 ----------

def content_key(path: str, content: dict) -> str:
    """使用記録の印。日付が分かれば '2027-01-07'、昔の番号だけのファイルは 'content_20'。"""
    base = os.path.basename(path)
    m = re.match(r"content_(\d{4}-\d{2}-\d{2})-\d{4}\.json$", base)
    if m:
        return m.group(1)
    dt = str(content.get("post_datetime") or "")
    if re.match(r"\d{4}/\d{2}/\d{2}", dt):
        return dt[:10].replace("/", "-")
    return os.path.splitext(base)[0]


def read_uses(paths: list) -> tuple:
    """content*.json から (読めた投稿の印の集合, {(テーマ, 名前): {印: メニュー}}) を作る。"""
    keys, uses = set(), {}
    for path in paths:
        try:
            with open(path, encoding="utf-8") as f:
                content = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(content, dict) or not isinstance(content.get("slides"), list):
            continue
        key = content_key(path, content)
        keys.add(key)
        for slide in content["slides"]:
            if slide.get("reuse_source") == "drive" and slide.get("reuse_filename"):
                name = (slide.get("reuse_theme"), nfc(slide["reuse_filename"]))
                uses.setdefault(name, {})[key] = content.get("menu") or ""
    return keys, uses


def content_paths(extra: list) -> list:
    """このリポジトリの分を正とし、無いものだけ extra から足す（同じ名前なら新しい方）。"""
    skip = {"content.json"}   # 作業用。中身は日付付きのファイルと同じ
    here = {os.path.basename(p): p for p in glob.glob("content*.json")}
    others = {}
    for d in extra:
        for p in glob.glob(os.path.join(glob.escape(d), "content*.json")):
            b = os.path.basename(p)
            if b not in here and (b not in others or os.path.getmtime(p) > os.path.getmtime(others[b])):
                others[b] = p
    return [p for b, p in sorted({**others, **here}.items()) if b not in skip]


def merge_uses(old: dict, keys: set, new: dict) -> dict:
    """今読めた投稿の記録は入れ替え、読めない昔の投稿の記録は残す。"""
    return {**{k: v for k, v in old.items() if k not in keys}, **new}


# ---------- Drive ----------

def list_files(service, folder_id: str) -> list:
    files, token = [], None
    while True:
        res = service.files().list(
            q=f"'{folder_id}' in parents and trashed=false and (mimeType contains 'image/' or mimeType contains 'video/')",
            fields=f"nextPageToken,files({FILE_FIELDS})", pageSize=200, orderBy="name", pageToken=token).execute()
        files += res.get("files", [])
        token = res.get("nextPageToken")
        if not token:
            return files


def drive_files(service) -> list:
    folders = [(k, v) for k, v in drive_manager.load_folder_ids().items() if v]
    found = service.files().list(
        q=f"name='{VIDEO_FOLDER}' and mimeType='application/vnd.google-apps.folder' and trashed=false",
        fields="files(id)").execute().get("files", [])
    folders += [(VIDEO, f["id"]) for f in found]
    out = []
    for theme, folder_id in folders:
        for f in list_files(service, folder_id):
            out.append({**f, "theme": theme})
    return out


def unique_files(files: list, known: set = frozenset()) -> list:
    """同じフォルダに同じ中身が2つあれば1つにする。名前が同じで中身が違うものは same_name を付ける。

    create_post.py は名前で写真を探すので、same_name の写真は狙って選べない。
    known（台帳にあるID）を優先して残す。回ごとに別の方が残ると、使用NGの印が消えるため。
    """
    seen, out, names = set(), [], {}
    for f in sorted(files, key=lambda f: f["id"] not in known):
        same = (f["theme"], nfc(f["name"]), f.get("md5Checksum") or f["id"])
        if same in seen:
            continue
        seen.add(same)
        out.append(f)
        names[same[:2]] = names.get(same[:2], 0) + 1
    return [{**f, "same_name": names[(f["theme"], nfc(f["name"]))] > 1} for f in out]


def length_of(f: dict) -> str:
    if not f["mimeType"].startswith("video/"):
        return ""
    sec = int((f.get("videoMediaMetadata") or {}).get("durationMillis") or 0) // 1000
    return f"{sec // 60}:{sec % 60:02}" if sec else "動画"


def thumbnail(f: dict, token: str) -> str:
    """Drive の縮小画像を小さな JPEG にして base64 で返す。取れなければ空文字（次の回にやり直す）。"""
    import requests
    from PIL import Image
    if not f.get("thumbnailLink"):
        return ""
    try:
        url = re.sub(r"=s\d+$", "=s400", f["thumbnailLink"])
        res = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=20)
        res.raise_for_status()
        im = Image.open(io.BytesIO(res.content)).convert("RGB")
        scale = THUMB_SIDE / min(im.size)
        if scale < 1:
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))))
        for quality in (55, 40, 25):
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=quality, optimize=True)
            data = base64.b64encode(buf.getvalue()).decode()
            if len(data) < CELL_MAX:
                return data
    except Exception as e:   # 1枚の失敗で全体を止めない。URL は出さない（認証が付いているため）
        print(f"  縮小画像を作れませんでした: {type(e).__name__}")
    return ""


# ---------- 台帳 ----------

def open_tab(create: bool = False):
    book = _with_retry("シート取得", open_book, 3, 5)
    try:
        return book.worksheet(TAB)
    except gspread.exceptions.WorksheetNotFound:
        if not create:
            return None
    # 必ず末尾に足す（投稿の処理は「1枚目のシート」を読むため）
    tab = book.add_worksheet(TAB, rows=2, cols=len(HEADER), index=len(book.worksheets()))
    tab.update(range_name="A1", values=[HEADER])
    tab.format("A:H", {"wrapStrategy": "CLIP"})
    tab.freeze(rows=1)
    tab.hide()
    return tab


def ng_photos() -> set:
    """使用NGの写真を {(テーマ, 名前)} で返す。台帳が無ければ空。"""
    tab = open_tab()
    if tab is None:
        return set()
    rows = _with_retry("素材の台帳の読み取り", lambda: tab.get("B2:G"), 3, 5)
    return {(r[1], nfc(r[0])) for r in rows if len(r) > 5 and r[5].strip() == NG}


def ng_slides(slides: list, ng: set) -> list:
    """使用NGの写真を使っているスライドを「スライド2: 名前」の形で返す。"""
    return [f"スライド{i}: {s['reuse_filename']}" for i, s in enumerate(slides, 1)
            if s.get("reuse_source") == "drive" and s.get("reuse_filename")
            and (s.get("reuse_theme"), nfc(s["reuse_filename"])) in ng]


def row_of(f: dict, uses: dict, thumb: str, ng: str = "") -> list:
    length = length_of(f) or ("同名あり" if f["same_name"] else "")
    return [f["id"], f["name"], f["theme"], f["createdTime"][:10], length,
            json.dumps(uses, ensure_ascii=False, sort_keys=True), ng, thumb]


def sync(extra: list):
    from google.auth.transport.requests import Request
    from google.oauth2.service_account import Credentials
    keys, uses = read_uses(content_paths(extra))
    files = drive_files(drive_manager._get_service())
    creds = Credentials.from_service_account_file("credentials.json", scopes=drive_manager.SCOPES)
    creds.refresh(Request())
    write_ledger(open_tab(create=True), files, keys, uses, lambda f: thumbnail(f, creds.token))


def write_ledger(tab, files: list, keys: set, uses: dict, make_thumb):
    """台帳を files に合わせる。

    一覧ページから使用NGの印が同時に書かれることがあるので、行は決して動かさない。
    無くなった素材の行は空にし、空の行は次の回から新しい素材に使う。
    """
    meta = _with_retry("素材の台帳の読み取り", lambda: tab.get("A2:G"), 3, 5)
    meta = [list(r) + [""] * (7 - len(r)) for r in meta]
    known = {r[0] for r in meta if r[0]}
    files = unique_files(files, known)
    by_id = {f["id"]: f for f in files}

    # 読み取りの失敗を「Drive から消えた」と取り違えない
    lost = {r[2] for r in meta if r[0]} - {f["theme"] for f in files}
    if not files or lost:
        raise SystemExit(f"Drive で1件も読めないフォルダがあります（{', '.join(sorted(lost)) or '全部'}）。台帳は変えません")
    gone = [(i, r) for i, r in enumerate(meta, 2) if r[0] and r[0] not in by_id]
    if len(gone) > max(50, len(known) // 4):
        raise SystemExit(f"台帳の{len(known)}件のうち{len(gone)}件が Drive に見つかりません。おかしいので台帳は変えません")

    updates = []
    for i, r in enumerate(meta, 2):
        f = by_id.get(r[0])
        if not f:
            continue
        try:
            old = json.loads(r[5] or "{}")
        except ValueError:
            old = {}
        new = row_of(f, merge_uses(old, keys, uses.get((f["theme"], nfc(f["name"])), {})), "")[:6]
        if new != r[:6]:
            updates.append({"range": f"A{i}:F{i}", "values": [new]})
    changed = len(updates)
    updates += [{"range": f"A{i}:H{i}", "values": [[""] * 8]} for i, _ in gone]
    if updates:
        _with_retry("素材の台帳の更新", lambda: tab.batch_update(updates, value_input_option="RAW"), 3, 5)

    # 入れ直された写真（同じフォルダ・同じ名前）には、使用NGの印を引き継ぐ
    ng = {(r[2], nfc(r[1])) for _, r in gone if r[6].strip() == NG}
    fresh = [f for f in files if f["id"] not in known]
    with ThreadPoolExecutor(8) as pool:
        thumbs = list(pool.map(make_thumb, fresh))
    rows = []
    for f, t in zip(fresh, thumbs):
        if t:
            name = (f["theme"], nfc(f["name"]))
            rows.append(row_of(f, uses.get(name, {}), t, NG if name in ng else ""))
    slots = [i for i, r in enumerate(meta, 2) if not r[0]]
    slots += range(len(meta) + 2, len(meta) + 2 + len(rows))
    slots = slots[:len(rows)]
    if slots and max(slots) > tab.row_count:
        tab.add_rows(max(slots) - tab.row_count)
    for i in range(0, len(rows), 80):
        # 書く場所を決めてあるので、やり直しても二重にならない
        chunk = [{"range": f"A{n}:H{n}", "values": [row]} for n, row in zip(slots[i:i + 80], rows[i:i + 80])]
        _with_retry("素材の追加", lambda chunk=chunk: tab.batch_update(chunk, value_input_option="RAW"), 3, 5)
    print(f"素材の台帳: 全{len(known) - len(gone) + len(rows)}件（追加{len(rows)}・更新{changed}・削除{len(gone)}・"
          f"縮小画像を作れず見送り{len(fresh) - len(rows)}）")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--extra", nargs="*", default=[], help="content*.json を探すほかのフォルダ")
    sync(ap.parse_args().extra)
