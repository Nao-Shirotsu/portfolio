/* =================================================================
   作品グリッドのメディア読み込み・動画再生制御

   1) 段階読み込み
      - HTML 側の画像/動画は src を data-src に置いてあり、初期表示では
        テキストだけが読み込まれる（build.py が生成）
      - ページ表示後、「すべての画像 → すべての動画」の順に、それぞれ
        ページの上から少数ずつ読み込み、読み込めたものからフェードインで表示する
      - スクロールして画面内（付近）に来たメディアは、画像同士・動画同士の中で
        先頭へ繰り上げる（動画が画像より先になることはない）

   2) 動画の再生制御
      - 読み込み済みかつ画面内の <video> だけ play()、画面外では pause()
      - prefers-reduced-motion: reduce のユーザーには自動再生しない
   ================================================================= */
(function () {
  "use strict";

  var MAX_PARALLEL = 2;     // 同時に読み込む本数
  var SLOT_TIMEOUT = 8000;  // 1件がこれ以上かかったら枠を次に譲る（読み込み自体は続く）

  var items = Array.prototype.slice.call(
    document.querySelectorAll(".work__media[data-lazy]")
  );
  if (items.length === 0) return;

  var hasIO = "IntersectionObserver" in window;
  var reduceMotionMQ =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)");

  function reduceMotion() {
    return !!(reduceMotionMQ && reduceMotionMQ.matches);
  }

  /* ---------------------------------------------------------------
     動画の再生制御
     --------------------------------------------------------------- */
  var visible = hasIO ? new WeakSet() : null; // 画面内にある動画

  function isVisible(video) {
    return visible ? visible.has(video) : true; // IO 非対応なら常に再生
  }

  /* 再生は失敗し得る（自動再生ポリシー等）ので必ず握りつぶす */
  function safePlay(video) {
    var p = video.play();
    if (p && typeof p.catch === "function") p.catch(function () {});
  }

  function updatePlayback(video) {
    if (!video.classList.contains("is-loaded")) return;
    if (!reduceMotion() && isVisible(video)) safePlay(video);
    else video.pause();
  }

  var videos = items.filter(function (el) { return el.tagName === "VIDEO"; });

  if (hasIO && videos.length) {
    var playObserver = new IntersectionObserver(
      function (entries) {
        entries.forEach(function (entry) {
          if (entry.isIntersecting) visible.add(entry.target);
          else visible.delete(entry.target);
          updatePlayback(entry.target);
        });
      },
      { threshold: 0.1 }
    );
    videos.forEach(function (v) { playObserver.observe(v); });
  }

  /* OS の「視差効果を減らす」設定が切り替わったら追従 */
  if (reduceMotionMQ) {
    var onChange = function () { videos.forEach(updatePlayback); };
    if (reduceMotionMQ.addEventListener) {
      reduceMotionMQ.addEventListener("change", onChange);
    } else if (reduceMotionMQ.addListener) {
      reduceMotionMQ.addListener(onChange); // 旧Safari互換
    }
  }

  /* ---------------------------------------------------------------
     段階読み込み（待ち行列）
     --------------------------------------------------------------- */
  /* 画像を先、動画を後にする（それぞれの中の並びは保つ） */
  function imagesFirst(list) {
    var isVideo = function (el) { return el.tagName === "VIDEO"; };
    return list.filter(function (el) { return !isVideo(el); }).concat(list.filter(isVideo));
  }

  var queue = imagesFirst(items); // 全画像 → 全動画（それぞれページ上の順）
  var active = 0;
  var activeImages = 0;      // 読み込み中の画像の数
  var started = false;       // window の load 後に true

  function markLoaded(el) {
    el.classList.add("is-loaded");
    if (el.tagName === "VIDEO") updatePlayback(el);
  }

  /* 実際の読み込みを開始し、完了（または失敗/タイムアウト）で done() を1回だけ呼ぶ */
  function startLoading(el, done) {
    var finished = false;
    var timer = setTimeout(finish, SLOT_TIMEOUT);
    function finish() {
      if (finished) return;
      finished = true;
      clearTimeout(timer);
      done();
    }

    if (el.tagName === "VIDEO") {
      el.addEventListener("loadeddata", function () { markLoaded(el); finish(); }, { once: true });
      el.addEventListener("error", finish, { once: true });
      Array.prototype.forEach.call(el.querySelectorAll("source[data-src]"), function (s) {
        s.src = s.getAttribute("data-src");
        s.removeAttribute("data-src");
        // <source> の読み込み失敗は video 側の error にならないため、ここで枠を解放
        s.addEventListener("error", finish, { once: true });
      });
      el.preload = "auto";
      el.load();
    } else {
      el.addEventListener("load", function () { markLoaded(el); finish(); }, { once: true });
      el.addEventListener("error", function () { markLoaded(el); finish(); }, { once: true });
      var picture = el.parentNode;
      if (picture && picture.tagName === "PICTURE") {
        Array.prototype.forEach.call(picture.querySelectorAll("source[data-srcset]"), function (s) {
          s.srcset = s.getAttribute("data-srcset");
          s.removeAttribute("data-srcset");
        });
      }
      el.src = el.getAttribute("data-src");
      el.removeAttribute("data-src");
      if (el.complete && el.naturalWidth) { markLoaded(el); finish(); } // キャッシュ済み
    }
  }

  function load(el) {
    var image = el.tagName === "VIDEO" ? 0 : 1;
    active++;
    activeImages += image;
    startLoading(el, function () {
      active--;
      activeImages -= image;
      pump();
    });
  }

  function pump() {
    if (!started) return;
    while (active < MAX_PARALLEL && queue.length) {
      // 動画は、読み込み中の画像がすべて終わってから始める
      if (queue[0].tagName === "VIDEO" && activeImages > 0) return;
      load(queue.shift());
    }
  }

  /* 画面内（付近）に来たメディアを画像・動画それぞれの中で先頭へ繰り上げる。
     スクロールするまでは働かせず、ページの上からの順を崩さない */
  if (hasIO) {
    var priorityObserver = new IntersectionObserver(
      function (entries) {
        var near = [];
        entries.forEach(function (entry) {
          if (!entry.isIntersecting) return;
          priorityObserver.unobserve(entry.target);
          var i = queue.indexOf(entry.target);
          if (i !== -1) {
            queue.splice(i, 1);
            near.push(entry.target);
          }
        });
        // 画面内のもの同士はページ上の順を保ったまま、画像・動画それぞれの先頭へ
        if (near.length) queue = imagesFirst(near.concat(queue));
        pump();
      },
      { rootMargin: "300px 0px" }
    );
    window.addEventListener("scroll", function () {
      queue.forEach(function (el) { priorityObserver.observe(el); });
    }, { once: true, passive: true });
  }

  /* テキスト等の描画を優先し、ページの読み込みが済んでからメディアを流し始める */
  function start() {
    started = true;
    pump();
  }
  if (document.readyState === "complete") start();
  else window.addEventListener("load", start, { once: true });
})();
