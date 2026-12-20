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
 */

var SHEET_NAME = 'シート1';
var COL_DATETIME = 1;   // A
var COL_STATUS = 7;     // G
var COL_PREVIEW = 8;    // H
var ACTIONS = { approve: '承認済み', hold: '保留', revise: '修正依頼' };
var REVISE_TAB = '修正依頼';  // 列: A=受付日時 B=投稿日時 C=指示 D=状態 E=メモ（revise_job.py と同じ）
var REVISE_MAX = 1000;
var REPO = 'spikesukeshun/miki-instagram';
var WORKFLOW = 'revise.yml';
var CHANGEABLE = ['確認待ち', '承認済み', '保留', '修正依頼', '修正済み（確認待ち）'];

// 合言葉が URL に残らないよう、読むときも書くときも POST で受ける（action が無ければ読むだけ）
function doPost(e) {
  var p = (e && e.parameter) || {};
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

function handle_(e, write) {
  var p = (e && e.parameter) || {};
  var key = PropertiesService.getScriptProperties().getProperty('APPROVAL_KEY');
  if (!key || p.key !== key) return { ok: false, error: '合言葉が違います' };
  var slug = String(p.slug || '');
  if (!/^\d{4}-\d{2}-\d{2}-\d{4}$/.test(slug)) return { ok: false, error: '投稿が分かりません' };

  var lock = LockService.getScriptLock();
  lock.waitLock(10000);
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
