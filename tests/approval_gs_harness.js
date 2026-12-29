// approval.gs を Node で動かすための代わりの部品。標準入力の JSON（rows, calls）を受けて結果を返す。
// test_posts_page.py から使う。ネットワークにもシートにも触らない。
const fs = require('fs'), vm = require('vm'), crypto = require('crypto'), path = require('path');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const rows = input.rows;
const revise = [];
const sheet = {
  getLastRow: () => rows.length + 1,
  getRange: (r, c, n, w) => ({
    getDisplayValues: () => rows.slice(r - 2, r - 2 + n).map(x => x.slice(c - 1, c - 1 + w)),
    setValue: v => { if (c !== 7) throw new Error('G列以外に書いた'); rows[r - 2][6] = v; },
  }),
};
const items = input.materials || [];
const shelf = input.materials && {
  getLastRow: () => items.length + 1,
  getRange: (r, c, n = 1, w = 1) => ({
    getDisplayValues: () => items.slice(r - 2, r - 2 + n).map(x => x.slice(c - 1, c - 1 + w)),
    setValue: v => { if (c !== 7) throw new Error('G列以外に書いた'); items[r - 2][6] = v; },
  }),
};
const tab = { appendRow: r => revise.push(r), getLastRow: () => revise.length + 1,
  getRange: () => ({ setValues: () => {} }) };
const ctx = {
  PropertiesService: { getScriptProperties: () => ({ getProperty: k => (k === 'APPROVAL_KEY' ? input.key : 'x') }) },
  LockService: { getScriptLock: () => ({ tryLock: () => !input.locked, releaseLock() {} }) },
  SpreadsheetApp: { getActive: () => ({ getSheetByName: n => (n === 'シート1' ? sheet : n === '素材' ? shelf : tab) }) },
  UrlFetchApp: { fetch: () => ({ getResponseCode: () => 204 }) },
  Utilities: { formatDate: () => 'now', DigestAlgorithm: { MD5: 1 }, Charset: { UTF_8: 1 },
    computeDigest: (a, s) => crypto.createHash('md5').update(s).digest(),
    base64EncodeWebSafe: b => Buffer.from(b).toString('base64').replace(/\+/g, '-').replace(/\//g, '_') },
  ContentService: { MimeType: { JSON: 1 }, createTextOutput: t => ({ setMimeType: () => t }) },
};
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../apps_script/approval.gs'), 'utf8'), ctx);
const results = [];
for (const c of input.calls) {
  if (c.edit) { rows[c.edit[0]][c.edit[1]] = c.edit[2]; continue; }
  if (c.rev === 'LAST') c.rev = results.filter(r => r.posts).pop().posts.find(p => p.slug === c.slug).rev;
  results.push(JSON.parse(ctx.doPost({ parameter: c })));
}
process.stdout.write(JSON.stringify({ results, rows, revise, materials: items }));
