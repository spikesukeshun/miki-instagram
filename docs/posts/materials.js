// 一覧ページの「素材」タブ。Drive の写真・動画を見渡し、使用NGの印を付け、投稿の差し替えに使う。
// 中身は合言葉を確かめる受け口（approval.gs の materials / thumbs）から読む。写真はこのページにもリポジトリにも置かない。
(function (root) {
  "use strict";
  var FOLDERS = { menu: "施術・メニュー紹介", bridal: "ブライダル・花嫁", lifestyle: "MIKIの世界観・日常", reward: "ご褒美・自分磨き", video: "動画" };
  var USES = [["", "全部"], ["new", "使った記録なし"], ["used", "使用済み"], ["ng", "使用NG"]];
  var PAGE = 60, BATCH = 20, LANES = 2;

  function norm(s) { return s.normalize("NFKC").toLowerCase(); }
  function filter(items, folder, use, word) {
    var w = norm(word.trim());
    return items.filter(function (m) {
      if (folder && m.folder !== folder) return false;
      if (w && norm(m.name).indexOf(w) < 0) return false;
      return use === "ng" ? m.ng : use === "new" ? !m.uses.length && !m.ng : use === "used" ? m.uses.length > 0 : true;
    });
  }
  function dateText(d) { return /^\d{4}-\d\d-\d\d/.test(d) ? +d.slice(0, 4) + "/" + +d.slice(5, 7) + "/" + +d.slice(8, 10) : "日付の記録なし"; }
  function whyNot(m) {
    return m.ng ? "使用NGなので選べません" : m.length === "同名あり" ? "同じ名前の別の写真があるので選べません。ドライブで名前を変えると選べます"
      : m.length ? "動画は、写真の差し替えには使えません" : "";
  }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function button(cls, text, click) { var b = el("button", cls, text); b.type = "button"; b.onclick = click; return b; }

  // 一覧と縮小画像の置き場。縮小画像は、画面に出す分だけ少しずつ読む
  function store(call) {
    var items = null, loading = null, queue = [], running = 0;
    function pump() {
      while (running < LANES && queue.length) {
        running++;
        (function (batch) {
          call({ action: "thumbs", ids: batch.map(function (q) { return q.m.id; }).join(",") }).then(function (res) {
            batch.forEach(function (q) {
              var t = res.ok && res.thumbs[q.m.id];
              if (t) q.m.src = "data:image/jpeg;base64," + t;
              q.done(!!t);
            });
          }).catch(function () { batch.forEach(function (q) { q.done(false); }); })
            .then(function () { running--; pump(); });
        })(queue.splice(0, BATCH));
      }
    }
    return {
      load: function (again) {
        if (again) { items = null; loading = null; }
        if (items) return Promise.resolve(items);
        if (loading) return loading;
        var mine = loading = call({ action: "materials" }).then(function (res) {
          if (!res.ok) throw new Error(res.error === "投稿が分かりません" ? "素材の準備がまだ終わっていません（Apps Script を新しいバージョンにすると使えます）。" : res.error);
          var got = res.items.sort(function (a, b) { return a.added < b.added ? 1 : a.added > b.added ? -1 : 0; });
          if (loading === mine) items = got;
          return got;
        });
        mine.catch(function () { if (loading === mine) loading = null; });
        return mine;
      },
      want: function (list) { queue = list; pump(); },   // 画面が変わったら、待っている分は捨てて入れ替える
      setNg: function (m, ng) {
        return call({ action: "material_ng", id: m.id, ng: ng ? "1" : "0" }).then(function (res) {
          if (!res.ok) throw new Error(res.error);
          m.ng = res.ng;
        });
      }
    };
  }

  // box に素材の一覧を描く。opt.pick があるときは、写真を1枚選ぶ画面になる。opt.use は「投稿に使う」を押したとき
  function mount(box, data, opt) {
    var folder = "", use = "", word = "", limit = PAGE, items = [];
    box.textContent = "";
    var q = el("input", "rv-input");
    q.type = "search"; q.placeholder = "名前で探す（例：candle）"; q.setAttribute("aria-label", "名前で探す");
    q.oninput = function () { word = q.value; limit = PAGE; draw(); };
    var c1 = el("div", "mt-chips"), c2 = el("div", "mt-chips"), num = el("div", "mt-num"), grid = el("div", "mt-grid");
    var more = button("mt-more", "もっと見る", function () { limit += PAGE; draw(); });
    var top = el("div", "mt-top");
    [q, c1, c2].forEach(function (e) { top.appendChild(e); });
    [top, num, grid, more].forEach(function (e) { box.appendChild(e); });

    function chips(row, list, now, set) {
      var left = row.scrollLeft;
      row.textContent = "";
      list.forEach(function (i) {
        var b = button(now === i[0] ? "on" : "", i[1], function () { set(i[0]); limit = PAGE; draw(); });
        b.setAttribute("aria-pressed", now === i[0]);
        row.appendChild(b);
      });
      row.scrollLeft = left;
    }
    function draw() {
      chips(c1, [["", "すべて"]].concat(Object.keys(FOLDERS).filter(function (k) {
        return !(opt.pick && k === "video") && items.some(function (m) { return m.folder === k; });
      }).map(function (k) { return [k, FOLDERS[k]]; })), folder, function (v) { folder = v; });
      chips(c2, opt.pick ? USES.slice(0, 3) : USES, use, function (v) { use = v; });
      var hit = filter(items, folder, use, word).filter(function (m) { return !opt.pick || !whyNot(m); });
      num.textContent = hit.length ? hit.length + "件" : "当てはまる素材がありません";
      more.hidden = hit.length <= limit;
      grid.textContent = "";
      var wants = [];
      hit.slice(0, limit).forEach(function (m) {
        var b = button("mt-cell" + (m.ng ? " ng" : ""), "", function () { if (opt.pick) opt.pick(m); else detail(m); });
        b.setAttribute("aria-label", m.name);
        function show() { var i = el("img"); i.alt = ""; i.src = m.src; b.insertBefore(i, b.firstChild); }
        if (m.src) show();
        else wants.push({ m: m, done: function (ok) { if (ok) show(); else b.insertBefore(el("span", "mt-none", "画像を読めません"), b.firstChild); } });
        if (m.ng) b.appendChild(el("span", "mt-badge bad", "使用NG"));
        else if (m.uses.length) b.appendChild(el("span", "mt-badge", "使用" + m.uses.length + "回"));
        if (m.folder === "video" || /^\d+:|^動画$/.test(m.length)) b.appendChild(el("span", "mt-badge len", "▶ " + m.length));
        grid.appendChild(b);
      });
      data.want(wants);
    }
    function detail(m) {
      var d = el("dialog", "mt-dialog"), head = d.appendChild(el("div", "mt-dhead"));
      head.appendChild(el("h2", "", m.name));
      head.appendChild(button("plain", "閉じる", function () { d.close(); }));
      if (m.src) { var i = d.appendChild(el("img", "mt-big")); i.alt = ""; i.src = m.src; }
      var body = d.appendChild(el("div", "mt-dbody"));
      function fill(note) {
        body.textContent = "";
        body.appendChild(el("p", "mt-num", (FOLDERS[m.folder] || m.folder) + "　追加日 " + dateText(m.added)));
        body.appendChild(el("h3", "", m.uses.length ? "使った投稿（" + m.uses.length + "回）" : "投稿に使った記録はありません"));
        var ul = body.appendChild(el("ul"));
        m.uses.forEach(function (u) { ul.appendChild(el("li", "", dateText(u[0]) + "　" + u[1])); });
        var why = whyNot(m);
        if (note || why) body.appendChild(el("p", "rv-note", note || why));
        var row = body.appendChild(el("div", "buttons"));
        var ng = row.appendChild(button("hold", m.ng ? "使用NGをやめる" : "使用NGにする", function () {
          ng.disabled = go.disabled = true; ng.textContent = "変えています…";
          data.setNg(m, !m.ng).then(function () { fill(); draw(); }, function (e) { fill("※変えられませんでした（" + e.message + "）"); });
        }));
        var go = row.appendChild(button("go", "投稿に使う", function () { opt.use(m, d, body); }));
        go.disabled = !!why;
      }
      fill();
      d.onclick = function (e) { if (e.target === d) d.close(); };
      d.onclose = function () { d.remove(); };
      document.body.appendChild(d);
      d.showModal();
    }
    function load(again) {
      num.textContent = "素材を読み込んでいます…";
      return data.load(again).then(function (got) { items = got; draw(); },
        function (e) { grid.textContent = ""; more.hidden = true; num.textContent = "※素材を読めませんでした（" + e.message + "）"; });
    }
    more.hidden = true;
    load();
    return { reload: function () { return load(true); }, show: function () { if (items.length) draw(); } };
  }

  var api = { FOLDERS: FOLDERS, filter: filter, whyNot: whyNot, dateText: dateText, store: store, mount: mount };
  if (typeof module !== "undefined") module.exports = api; else root.Materials = api;
})(this);
