// 一覧ページの「修正を頼む」。直したい所をタップで選ぶと、依頼文ができる。
// 選択肢は、過去の依頼に多かったもの（文を消す・変える、写真を替える、位置をずらす、タグの入れ替え）に合わせている。
// 送るのは文章だけ。受け口（approval.gs）と自動の修正（revise.yml）は、手で書いた依頼と同じように扱う。
(function (root) {
  "use strict";
  var MAX = 1000;   // approval.gs の REVISE_MAX と同じ
  // スライドの項目のうち、画像に出る文ではないもの
  var NOT_TEXT = /^(type|variant|layout|mark|icon|face|highlight|list_marker|filename|.*_(strategy|source|theme|filename|path|prompt|reason))$/;
  var KINDS = ["ボディ", "お顔", "お部屋", "ジャグジー", "季節を感じるもの"];
  var MOVES = {
    "少し下げる": "写真を0.1下げる（上の方をもっと見せる）",
    "もっと下げる": "写真を0.2下げる（上の方をもっと見せる）",
    "少し上げる": "写真を0.1上げる（下の方をもっと見せる）",
    "もっと上げる": "写真を0.2上げる（下の方をもっと見せる）"
  };
  var MORE = ["文字を短く", "やわらかい言い方に", "文字を大きく", "写真を明るく", "文字が写真にかぶっているのを直す"];
  var BASE_TAGS = ["#アラサー美容", "#アラフォー美容", "#東京エステ", "#港区エステ", "#ブライダルエステ東京", "#プレ花嫁", "#ジャグジー", "#完全個室"];

  function slideTexts(slide) {
    var out = [];
    (function walk(v, key) {
      if (Array.isArray(v)) v.forEach(function (x) { walk(x, key); });
      else if (v && typeof v === "object") Object.keys(v).forEach(function (k) { if (!NOT_TEXT.test(k)) walk(v[k], k); });
      else if (typeof v === "string" && v.trim()) {
        out.push({ text: v, fixed: slide.type === "cta" && (key === "title" || key === "subtitle") });
      }
    })(slide, "");
    return out;
  }
  function captionLines(caption) {
    return caption.split("\n").filter(function (l) { return l.trim(); }).map(function (l) {
      var t = l.trim();
      return { text: t, fixed: t === "MIKIです。" || t.indexOf("MIKI指名 Instagram限定") === 0 || t.indexOf("※ギフト") === 0 };
    });
  }
  function tagList(s) { return s.split(/\s+/).filter(String); }
  function same(a, b) { return a.replace(/\s+/g, "") === b.replace(/\s+/g, ""); }

  function newDraft() { return { slides: {}, caption: {}, cut: {}, add: {}, addText: "", memo: "" }; }
  function newSlide() { return { edits: {}, photo: "", mat: null, move: "", more: {} }; }

  function editLines(texts, edits) {
    return Object.keys(edits).map(function (k) {
      if (!texts[k]) return "";
      var e = edits[k], old = "「" + texts[k].text + "」", now = e.text.trim();
      if (e.kind === "del") return old + "を削除";
      if (!now || (e.kind === "chg" && now === texts[k].text.trim())) return "";
      return e.kind === "add" ? old + "の下に「" + now + "」を足す" : old + "を「" + now + "」に変更";
    }).filter(String);
  }
  function slideLines(texts, s) {
    var a = editLines(texts, s.edits);
    if (s.photo === "mat") a.push("写真を「" + s.mat.name + "」（" + s.mat.folder + "のフォルダ）に変更");
    else if (s.photo) a.push("写真を" + (s.photo === "any" ? "別の" : s.photo + "の") + "写真に変更");
    if (s.move) a.push(MOVES[s.move]);
    return a.concat(Object.keys(s.more));
  }
  function addedTags(d) {
    var typed = d.addText.split(/[\s、,，]+/).filter(String).map(function (t) { return "#" + t.replace(/^[#＃]+/, ""); })
      .filter(function (t) { return t.length > 1; });
    return Object.keys(d.add).concat(typed).filter(function (t, i, all) { return all.indexOf(t) === i; });
  }
  // 選んだ内容 → 依頼文
  function compose(post, d) {
    var out = [];
    function part(title, lines) { if (lines.length) out.push("【" + title + "】\n" + lines.map(function (l) { return "・" + l; }).join("\n")); }
    Object.keys(d.slides).map(Number).sort(function (a, b) { return a - b; }).forEach(function (k) {
      if (post.slides && k >= post.slides.length) return;   // いつも付ける画像は変えられない
      part((k + 1) + "枚目", slideLines((post.slides || [])[k] || [], d.slides[k]));
    });
    part("キャプション", editLines(post.caption, d.caption));
    var tags = [], cut = Object.keys(d.cut), add = addedTags(d);
    if (cut.length) tags.push("削除：" + cut.join(" "));
    if (add.length) tags.push("追加：" + add.join(" "));
    part("ハッシュタグ", tags);
    if (d.memo.trim()) out.push("【補足】\n" + d.memo.trim());
    return out.join("\n");
  }

  // box に選ぶ画面を描く。post = { images: [URL], slides: [[文]] か null（読めなかった）, loading, caption, tags, suggest, pick(選んだとき), start }
  function mount(box, post, d, changed) {
    var tab = "slide", at = post.start || 0, open = null;
    function el(tag, cls, text) {
      var e = document.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }
    function chip(row, text, on, click) {
      var b = el("button", on ? "on" : "", text);
      b.type = "button";
      b.setAttribute("aria-pressed", !!on);
      b.onclick = click;
      row.appendChild(b);
    }
    function row() { return box.appendChild(el("div", "rv-chips")); }
    function head(t) { box.appendChild(el("h2", "rv-head", t)); }
    function field(label, value, set, area) {
      var i = el(area ? "textarea" : "input", "rv-input");
      if (!area) i.type = "text";
      i.placeholder = label; i.value = value; i.maxLength = MAX;
      i.setAttribute("aria-label", label);
      i.oninput = function () { set(i.value); changed(); };
      return i;
    }
    function toggle(o, k) { if (o[k]) delete o[k]; else o[k] = true; draw(); }

    function textList(texts, edits, canAdd) {
      texts.forEach(function (t, k) {
        var e = edits[k], line = box.appendChild(el("div", "rv-line" + (e ? " " + e.kind : "")));
        if (t.fixed) {
          line.className += " fixed";
          line.appendChild(el("div", "", t.text));
          line.appendChild(el("small", "", "いつも同じ文言なので変えられません"));
          return;
        }
        var b = el("button", "rv-text", t.text);
        b.type = "button";
        b.setAttribute("aria-expanded", open === k);
        b.onclick = function () { open = open === k ? null : k; draw(); };
        line.appendChild(b);
        if (open !== k) {
          if (e && e.kind !== "del") line.appendChild(el("div", "rv-new", (e.kind === "add" ? "＋ " : "→ ") + (e.text.trim() || "（まだ入力していません）")));
          return;
        }
        function set(kind, text) {
          if (e && e.kind === kind) delete edits[k]; else edits[k] = { kind: kind, text: text };
          draw(kind !== "del");
        }
        if (e && e.kind !== "del") {
          var a = field("新しい文（音声入力も使えます）", e.text, function (v) { e.text = v; }, true);
          a.rows = Math.max(2, e.text.split("\n").length);
          line.appendChild(a);
        }
        var c = line.appendChild(el("div", "rv-chips"));
        chip(c, "この文を消す", e && e.kind === "del", function () { set("del", ""); });
        chip(c, "別の文に変える", e && e.kind === "chg", function () { set("chg", t.text); });
        if (canAdd) chip(c, "この下に足す", e && e.kind === "add", function () { set("add", ""); });
      });
    }

    function slideTab() {
      var strip = box.appendChild(el("div", "rv-strip"));
      post.images.forEach(function (u, k) {
        var b = el("button", k === at ? "on" : ""), i = el("img");
        b.type = "button";
        b.setAttribute("aria-label", (k + 1) + "枚目");
        b.setAttribute("aria-pressed", k === at);
        i.src = u; i.alt = "";
        b.appendChild(i);
        if (d.slides[k] && slideLines((post.slides || [])[k] || [], d.slides[k]).length) b.appendChild(el("i", "", "✓"));
        b.onclick = function () { at = k; open = null; draw(); };
        strip.appendChild(b);
      });
      if (post.slides && at >= post.slides.length) {
        box.appendChild(el("p", "rv-note", "この画像は、いつも同じものを付けているので変えられません。"));
        return strip;
      }
      var s = d.slides[at] || (d.slides[at] = newSlide());
      head((at + 1) + "枚目の文（直したい文をタップ）");
      if (post.slides) textList(post.slides[at], s.edits, false);
      else box.appendChild(el("p", "rv-note", post.loading ? "画像の文を読み込んでいます…" : "画像の文を読めませんでした。直したい文は、下の「補足」に書いてください。"));
      head("写真を替える");
      var r = row();
      function photo(v) { return function () { s.photo = s.photo === v ? "" : v; draw(); }; }
      chip(r, "素材から選ぶ", s.photo === "mat", function () { post.pick(function (m) { s.photo = "mat"; s.mat = m; draw(); }); });
      chip(r, "おまかせ", s.photo === "any", photo("any"));
      KINDS.forEach(function (k) { chip(r, k, s.photo === k, photo(k)); });
      if (s.photo === "mat") {
        var got = box.appendChild(el("div", "rv-picked"));
        if (s.mat.src) { var im = got.appendChild(el("img")); im.src = s.mat.src; im.alt = ""; }
        got.appendChild(el("span", "", s.mat.name));
        var no = got.appendChild(el("button", "plain", "やめる"));
        no.type = "button";
        no.onclick = function () { s.photo = ""; s.mat = null; draw(); };
      }
      head("写真の位置");
      r = row();
      Object.keys(MOVES).forEach(function (m) { chip(r, m, s.move === m, function () { s.move = s.move === m ? "" : m; draw(); }); });
      var more = el("details", "rv-more");
      more.open = Object.keys(s.more).length > 0;
      more.appendChild(el("summary", "", "そのほかの直し方"));
      r = more.appendChild(el("div", "rv-chips"));
      MORE.forEach(function (m) { chip(r, m, s.more[m], function () { toggle(s.more, m); }); });
      box.appendChild(more);
      box.appendChild(el("p", "rv-note", "画像の文を直すと、キャプションの同じ内容も一緒に直します。"));
      return strip;
    }

    function tagTab() {
      head("外したいタグをタップ");
      var r = row();
      post.tags.forEach(function (t) { chip(r, t, false, function () { toggle(d.cut, t); }); if (d.cut[t]) { r.lastChild.className = "cut"; r.lastChild.setAttribute("aria-pressed", "true"); } });
      head("足したいタグをタップ");
      r = row();
      post.suggest.forEach(function (t) { chip(r, t, d.add[t], function () { toggle(d.add, t); }); });
      box.appendChild(field("ほかに足したいタグ", d.addText, function (v) { d.addText = v; }));
    }

    function draw(focus) {
      var old = box.querySelector(".rv-strip"), left = old ? old.scrollLeft : 0;
      box.textContent = "";
      var tabs = box.appendChild(el("div", "rv-tabs"));
      [["slide", "画像"], ["caption", "キャプション"], ["tag", "ハッシュタグ"]].forEach(function (t) {
        chip(tabs, t[1], tab === t[0], function () { tab = t[0]; open = null; draw(); });
      });
      if (tab === "slide") slideTab().scrollLeft = left;
      else if (tab === "caption") { head("直したい文をタップ"); textList(post.caption, d.caption, true); }
      else tagTab();
      head("補足（なくても大丈夫です）");
      box.appendChild(field("ひとこと（音声入力も使えます）", d.memo, function (v) { d.memo = v; }, true)).rows = 2;
      changed();
      var a = focus && box.querySelector(".rv-line textarea");
      if (a) a.focus();
    }
    draw();
    return { draw: draw };
  }

  var api = { MAX: MAX, BASE_TAGS: BASE_TAGS, slideTexts: slideTexts, captionLines: captionLines, tagList: tagList, same: same,
              newDraft: newDraft, newSlide: newSlide, compose: compose, mount: mount };
  if (typeof module !== "undefined") module.exports = api; else root.Revise = api;
})(this);
