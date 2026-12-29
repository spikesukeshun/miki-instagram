/**
 * プレビューページの「承認する」「保留にする」ボタンを、シートのステータス（G列）に反映する。
 *
 * 置き場所: 投稿管理のスプレッドシート →「拡張機能」→「Apps Script」に貼り付けて、
 *           ウェブアプリとして公開する（手順は apps_script/README.md）。
 *
 * 安全のための決まり:
 *   - 合言葉（スクリプト プロパティ APPROVAL_KEY）が合わない呼び出しは何もしない
 *   - 書き換えるのは G列（ステータス）だけ。A〜H 以外の列には触らない
 *   - 「投稿済み」「エラー：…」の行と、投稿日時を過ぎた行は変えない
 *   - 変えてよい値は「承認済み」「保留」「修正依頼」の3つだけ
 *   - 「修正依頼」のときは、指示の文を「修正依頼」タブに残し、GitHub Actions（revise.yml）に合図を送る。
 *     合図に使う鍵はスクリプト プロパティ GITHUB_DISPATCH_TOKEN（Actions を動かす権限だけの鍵）
 *   - 一覧ページ（docs/posts/）には action=list で投稿の中身を返す。読むだけで、合言葉が要るのは同じ。
 *     H列の合言葉（# 以降）は外して返す
 *   - 「素材」タブには materials（一覧）・thumbs（縮小画像）・material_ng（使用NGの印）で応える。書くのは G列だけ
 */

var SHEET_NAME = 'シート1';
var COL_DATETIME = 1;   // A
var COL_MENU = 2;       // B
var COL_FILES = 3;      // C
var COL_CAPTION = 4;    // D
var COL_HASHTAGS = 5;   // E
var COL_STATUS = 7;     // G
var COL_PREVIEW = 8;    // H
var ACTIONS = { approve: '承認済み', hold: '保留', revise: '修正依頼' };
var REVISE_TAB = '修正依頼';  // 列: A=受付日時 B=投稿日時 C=指示 D=状態 E=メモ（revise_job.py と同じ）
var REVISE_MAX = 1000;
var REPO = 'spikesukeshun/miki-instagram';
var WORKFLOW = 'revise.yml';
var MATERIAL_TAB = '素材';  // materials.py が作る台帳。A=ID B=名前 C=フォルダ D=追加日 E=長さ F=使った投稿 G=使用NG H=縮小画像
var MATERIAL_NG = 7, MATERIAL_THUMB = 8;
var THUMBS_MAX = 40;
var LIST_PAST_DAYS = 14;  // 予定を過ぎても投稿されていない行を、一覧に何日分まで出すか
var CHANGEABLE = ['確認待ち', '承認済み', '保留', '修正依頼', '修正済み（確認待ち）'];

// 合言葉が URL に残らないよう、読むときも書くときも POST で受ける（action が無ければ読むだけ）
function doPost(e) {
  var p = (e && e.parameter) || {};
  if (p.action === 'list') return respond_(list_(p));
  if (p.action === 'materials') return respond_(materials_(p));
  if (p.action === 'thumbs') return respond_(thumbs_(p));
  if (p.action === 'material_ng') return respond_(materialNg_(p));
  var res = handle_(e, !!p.action);
  if (res.dispatchRow) {
    // GitHub への合図はロックを外してから送る（通信待ちで他のボタンを待たせない）
    var row = res.dispatchRow;
    delete res.dispatchRow;
    var sent = dispatch_();
    if (!sent.ok) {
      reviseTab_().getRange(row, 4, 1, 2).setValues([['送信失敗', sent.error]]);
      res.note = '受け付けましたが、自動の修正を始められませんでした（' + sent.error + '）';
    }
  }
  return respond_(res);
}

function keyOk_(p) {
  var key = PropertiesService.getScriptProperties().getProperty('APPROVAL_KEY');
  return !!key && p.key === key;
}

// 一覧ページ用。これからの投稿と、予定を過ぎたのに投稿されていない投稿を日時順に返す
function list_(p) {
  if (!keyOk_(p)) return { ok: false, error: '合言葉が違います' };
  var sheet = SpreadsheetApp.getActive().getSheetByName(SHEET_NAME);
  var last = sheet.getLastRow();
  var values = last < 2 ? [] : sheet.getRange(2, 1, last - 1, COL_PREVIEW).getDisplayValues();
  var now = new Date();
  var oldest = new Date(now.getTime() - LIST_PAST_DAYS * 24 * 60 * 60 * 1000);
  var posts = [];
  for (var i = 0; i < values.length; i++) {
    var v = values[i];
    var dt = String(v[COL_DATETIME - 1]).trim();
    var status = String(v[COL_STATUS - 1]).trim();
    if (!/^\d{4}\/\d{2}\/\d{2} \d{2}:\d{2}$/.test(dt) || status === '投稿済み') continue;
    var when = parseDate_(dt);
    if (when < oldest) continue;
    posts.push({
      slug: dt.replace(/\//g, '-').replace(' ', '-').replace(':', ''),
      datetime: dt,
      past: when <= now,
      menu: String(v[COL_MENU - 1]).trim(),
      files: String(v[COL_FILES - 1]).split(',').map(function (f) { return f.trim(); }).filter(String),
      caption: String(v[COL_CAPTION - 1]),
      hashtags: String(v[COL_HASHTAGS - 1]),
      status: status,
      preview: String(v[COL_PREVIEW - 1]).trim().split('#')[0],  // # 以降の合言葉は返さない
      rev: rev_(v)
    });
  }
  posts.sort(function (a, b) { return a.datetime < b.datetime ? -1 : a.datetime > b.datetime ? 1 : 0; });
  return { ok: true, posts: posts };
}

// ---- 素材（一覧ページの「素材」タブ）----

function materialTab_() {
  var tab = SpreadsheetApp.getActive().getSheetByName(MATERIAL_TAB);
  return tab && tab.getLastRow() >= 2 ? tab : null;
}

function materials_(p) {
  if (!keyOk_(p)) return { ok: false, error: '合言葉が違います' };
  var tab = materialTab_();
  if (!tab) return { ok: false, error: '素材の台帳がまだありません' };
  var items = tab.getRange(2, 1, tab.getLastRow() - 1, MATERIAL_NG).getDisplayValues().filter(function (v) { return v[0]; })
    .map(function (v) {
      var uses = {};
      try { uses = JSON.parse(v[5] || '{}'); } catch (err) {}
      return { id: v[0], name: v[1], folder: v[2], added: v[3], length: v[4], ng: v[6] === 'NG',
               uses: Object.keys(uses).sort().reverse().map(function (k) { return [k, uses[k]]; }) };
    });
  return { ok: true, items: items };
}

// 縮小画像を、頼まれた分だけ返す。続いた行はまとめて読む
function thumbs_(p) {
  if (!keyOk_(p)) return { ok: false, error: '合言葉が違います' };
  var ids = String(p.ids || '').split(',').filter(String);
  if (!ids.length || ids.length > THUMBS_MAX) return { ok: false, error: '画像の数が正しくありません' };
  var tab = materialTab_();
  if (!tab) return { ok: false, error: '素材の台帳がまだありません' };
  var all = tab.getRange(2, 1, tab.getLastRow() - 1, 1).getDisplayValues().map(function (v) { return v[0]; });
  var rows = ids.map(function (id) { return all.indexOf(id); }).filter(function (i) { return i >= 0; })
    .sort(function (a, b) { return a - b; });
  var thumbs = {};
  for (var i = 0; i < rows.length;) {
    var n = 1;
    while (i + n < rows.length && rows[i + n] === rows[i] + n) n++;
    // ID と画像を一緒に読む。読む間に行がずれても、別の写真と取り違えない
    var got = tab.getRange(rows[i] + 2, 1, n, MATERIAL_THUMB).getDisplayValues();
    got.forEach(function (v) { if (ids.indexOf(v[0]) >= 0) thumbs[v[0]] = v[MATERIAL_THUMB - 1]; });
    i += n;
  }
  return { ok: true, thumbs: thumbs };
}

function materialNg_(p) {
  if (!keyOk_(p)) return { ok: false, error: '合言葉が違います' };
  if (p.ng !== '1' && p.ng !== '0') return { ok: false, error: '使用NGの指定が正しくありません' };
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) return { ok: false, error: '混み合っています。少し待ってからもう一度押してください' };
  try {
    var tab = materialTab_();
    var all = tab ? tab.getRange(2, 1, tab.getLastRow() - 1, 1).getDisplayValues().map(function (v) { return v[0]; }) : [];
    var i = p.id ? all.indexOf(p.id) : -1;
    if (i < 0) return { ok: false, error: '素材が見つかりません' };
    tab.getRange(i + 2, MATERIAL_NG).setValue(p.ng === '1' ? 'NG' : '');
    return { ok: true, ng: p.ng === '1' };
  } finally {
    lock.releaseLock();
  }
}

// 投稿の中身（画像・本文・ハッシュタグ・プレビュー）の印。中身が変わると変わる。
// 一覧ページを開いたあとに中身が直されたとき、見ていない内容を承認しないために使う
function rev_(v) {
  var src = [v[COL_FILES - 1], v[COL_CAPTION - 1], v[COL_HASHTAGS - 1], v[COL_PREVIEW - 1]].join('\n');
  return Utilities.base64EncodeWebSafe(
    Utilities.computeDigest(Utilities.DigestAlgorithm.MD5, src, Utilities.Charset.UTF_8));
}

function handle_(e, write) {
  var p = (e && e.parameter) || {};
  if (!keyOk_(p)) return { ok: false, error: '合言葉が違います' };
  var slug = String(p.slug || '');
  if (!/^\d{4}-\d{2}-\d{2}-\d{4}$/.test(slug)) return { ok: false, error: '投稿が分かりません' };

  var lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) return { ok: false, error: '混み合っています。少し待ってからもう一度押してください' };
  try {
    var sheet = SpreadsheetApp.getActive().getSheetByName(SHEET_NAME);
    var last = sheet.getLastRow();
    if (last < 2) return { ok: false, error: '投稿が見つかりません' };
    var values = sheet.getRange(2, 1, last - 1, COL_PREVIEW).getDisplayValues();
    var dt = slug.slice(0, 4) + '/' + slug.slice(5, 7) + '/' + slug.slice(8, 10) + ' ' +
             slug.slice(11, 13) + ':' + slug.slice(13, 15);
    var hits = [];
    for (var j = 0; j < values.length; j++) {
      if (String(values[j][COL_DATETIME - 1]).trim() === dt) hits.push(j);
    }
    if (hits.length > 1) {
      // 同じ日時の行が2つ以上あると、どちらのページの話か分からない。別の行を承認しないよう何もしない
      return { ok: false, error: '同じ日時の行が' + hits.length + 'つあります。シートで直してください' };
    }
    for (var k = 0; k < hits.length; k++) {
      var i = hits[k];
      var row = i + 2;
      var status = String(values[i][COL_STATUS - 1]).trim();
      if (!write) return { ok: true, status: status, datetime: dt };

      var next = ACTIONS[p.action];
      if (!next) return { ok: false, error: 'ボタンの種類が分かりません', status: status };
      if (CHANGEABLE.indexOf(status) < 0) {
        return { ok: false, error: '「' + status + '」の投稿は変えられません', status: status };
      }
      if (parseDate_(dt) <= new Date()) {
        return { ok: false, error: '投稿日時を過ぎているので変えられません', status: status };
      }
      if (p.action === 'approve' && status === '修正依頼') {
        // 直している途中に承認すると、直す前の内容が投稿されうる
        return { ok: false, error: '修正の途中なので、直し終わってから承認してください', status: status };
      }
      if (p.action === 'approve' && p.rev && p.rev !== rev_(values[i])) {
        return { ok: false, stale: true, error: '開いたあとに内容が変わっています。新しい内容を確認してください', status: status };
      }
      if (p.action === 'revise') {
        var text = String(p.text || '').trim();
        if (!text) return { ok: false, error: '直してほしいことを書いてください', status: status };
        if (text.length > REVISE_MAX) return { ok: false, error: REVISE_MAX + '文字以内で書いてください', status: status };
        sheet.getRange(row, COL_STATUS).setValue(next);
        var tab = reviseTab_();
        tab.appendRow([Utilities.formatDate(new Date(), 'Asia/Tokyo', 'yyyy/MM/dd HH:mm'), "'" + dt, text, '受付', '']);
        return { ok: true, status: next, datetime: dt, dispatchRow: tab.getLastRow(),
                 note: '受け付けました。直し終わったらLINEでお知らせします' };
      }
      sheet.getRange(row, COL_STATUS).setValue(next);
      return { ok: true, status: next, datetime: dt };
    }
    return { ok: false, error: 'シートに見つかりません' };
  } finally {
    lock.releaseLock();
  }
}

function reviseTab_() {
  var book = SpreadsheetApp.getActive();
  var tab = book.getSheetByName(REVISE_TAB);
  if (!tab) {
    tab = book.insertSheet(REVISE_TAB);
    tab.appendRow(['受付日時', '投稿日時', '指示', '状態', 'メモ']);
    tab.setFrozenRows(1);
  }
  return tab;
}

// GitHub Actions の revise.yml を動かす。依頼の中身は送らない（ワークフローが「修正依頼」タブを読む）
function dispatch_() {
  var token = PropertiesService.getScriptProperties().getProperty('GITHUB_DISPATCH_TOKEN');
  if (!token) return { ok: false, error: 'GitHub の鍵が未設定' };
  try {
    var res = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows/' + WORKFLOW + '/dispatches', {
      method: 'post', contentType: 'application/json', muteHttpExceptions: true,
      headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json',
                 'X-GitHub-Api-Version': '2022-11-28' },
      payload: JSON.stringify({ ref: 'main' })
    });
    var code = res.getResponseCode();
    return code === 204 ? { ok: true } : { ok: false, error: 'GitHub ' + code };
  } catch (err) {
    return { ok: false, error: '通信エラー' };
  }
}

function parseDate_(dt) {
  // シートの日時は日本時間。Apps Script のタイムゾーンを Asia/Tokyo にしておくこと
  var m = dt.match(/^(\d{4})\/(\d{2})\/(\d{2}) (\d{2}):(\d{2})$/);
  return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]);
}

function respond_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
