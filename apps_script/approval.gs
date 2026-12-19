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
 *   - 変えてよい値は「承認済み」「保留」の2つだけ
 */

var SHEET_NAME = 'シート1';
var COL_DATETIME = 1;   // A
var COL_STATUS = 7;     // G
var COL_PREVIEW = 8;    // H
var ACTIONS = { approve: '承認済み', hold: '保留' };
var CHANGEABLE = ['確認待ち', '承認済み', '保留', '修正依頼', '修正済み（確認待ち）'];

// 合言葉が URL に残らないよう、読むときも書くときも POST で受ける（action が無ければ読むだけ）
function doPost(e) {
  var p = (e && e.parameter) || {};
  return respond_(handle_(e, !!p.action));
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
      sheet.getRange(row, COL_STATUS).setValue(next);
      return { ok: true, status: next, datetime: dt };
    }
    return { ok: false, error: 'シートに見つかりません' };
  } finally {
    lock.releaseLock();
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
