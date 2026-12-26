#!/usr/bin/env python3
"""ローカル編集ツール: ブラウザで作品を D&D 追加 → build.py → git commit/push まで行う。

使い方:
    editor.bat をダブルクリック（または python editor.py）
    → ブラウザで http://127.0.0.1:8765/ が開く。コンソールを閉じると終了。

依存は Python 標準ライブラリのみ。127.0.0.1 にだけ待ち受ける。
"""

import json
import re
import shutil
import subprocess
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent
WORKS = ROOT / "works"
PORT = 8765
ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}

PREFIX_RE = re.compile(r"^(\d+)-")
SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
FILE_RE = re.compile(r"^(video\.mp4|image(-\d+)?\.(jpg|png))$")

created = set()  # このセッションで作った作品フォルダ（失敗時の後始末を許すのはこれだけ）


def categories():
    out = []
    for p in sorted(WORKS.iterdir(), key=lambda p: p.name):
        if p.is_dir() and PREFIX_RE.match(p.name):
            label_file = p / "_label.txt"
            label = label_file.read_text(encoding="utf-8").splitlines()[0].strip() if label_file.is_file() else p.name
            out.append({"dir": p.name, "label": label})
    return out


def work_dir(rel: str) -> Path:
    """「カテゴリ/作品」形式の相対パスを検証して絶対パスにする。"""
    parts = rel.split("/")
    if len(parts) != 2 or parts[0] not in {c["dir"] for c in categories()}:
        raise ValueError(f"不正なフォルダ: {rel}")
    if not re.fullmatch(r"\d{3}-" + SLUG_RE.pattern[1:-1], parts[1]):
        raise ValueError(f"不正なフォルダ: {rel}")
    return WORKS / parts[0] / parts[1]


def git(*args):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return r.returncode, (r.stdout + r.stderr).strip()


def create_work(data):
    cat = data.get("category", "")
    if cat not in {c["dir"] for c in categories()}:
        raise ValueError("カテゴリを選んでください")
    slug = data.get("slug", "").strip()
    if not SLUG_RE.match(slug):
        raise ValueError("フォルダ名は半角英小文字・数字・ハイフンで入力してください")
    caption = [ln.strip() for ln in data.get("caption", "").splitlines() if ln.strip()]
    if not caption:
        raise ValueError("キャプションを入力してください")
    media = data.get("media", [])
    if not media:
        raise ValueError("画像か動画をドロップしてください")

    cat_dir = WORKS / cat
    nums = [int(PREFIX_RE.match(p.name).group(1)) for p in cat_dir.iterdir()
            if p.is_dir() and PREFIX_RE.match(p.name)]
    if any(p.name.split("-", 1)[1] == slug for p in cat_dir.iterdir() if p.is_dir() and "-" in p.name):
        raise ValueError(f"「{slug}」はこのカテゴリに既にあります")
    name = f"{max(nums, default=0) + 1:03d}-{slug}"

    meta = []
    keys = []
    for m in media:
        if not FILE_RE.match(m.get("file", "")):
            raise ValueError(f"不正なファイル名: {m.get('file')}")
        key = m["file"].rsplit(".", 1)[0]
        keys.append(key)
        url = m.get("url", "").strip()
        if url:
            if not re.match(r"^https?://\S+$", url):
                raise ValueError(f"URL が不正です: {url}")
            title = " ".join(m.get("title", "").split())
            meta.append(f"{key} {url} {title}".rstrip())
    vertical = [m["file"].rsplit(".", 1)[0] for m in media if m.get("shape") == "vertical"]
    square = [m["file"].rsplit(".", 1)[0] for m in media if m.get("shape") == "square"]
    head = []
    if len(keys) > 1:
        head.append("order " + " ".join(keys))
    if vertical:
        head.append("vertical " + " ".join(vertical))
    if square:
        head.append("square " + " ".join(square))
    meta = head + meta

    text = "\n".join(caption) + ("\n\n" + "\n".join(meta) if meta else "") + "\n"
    path = cat_dir / name
    path.mkdir()
    created.add(path)
    (path / "caption.txt").write_text(text, encoding="utf-8")
    return {"dir": f"{cat}/{name}"}


def publish(data):
    rel = data.get("dir", "")
    path = work_dir(rel)
    if not path.is_dir():
        raise ValueError(f"フォルダがありません: {rel}")
    log = []
    r = subprocess.run([sys.executable, "build.py"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    log.append((r.stdout + r.stderr).strip())
    if r.returncode != 0:
        raise ValueError("build.py が失敗しました\n" + "\n".join(log))

    paths = [f"works/{rel}", "index.html"]
    code, out = git("add", "--", *paths)
    if code:
        raise ValueError(out)
    code, _ = git("diff", "--cached", "--quiet", "--", *paths)
    if code:  # 差分あり → コミット
        caption = (path / "caption.txt").read_text(encoding="utf-8").splitlines()[0]
        code, out = git("commit", "-m", f"作品追加: {caption}", "--", *paths)
        log.append(out)
        if code:
            raise ValueError("\n".join(log))
    code, out = git("push")
    log.append(out)
    if code:
        raise ValueError("push に失敗しました（コミットは済んでいます。もう一度 Push で再試行できます）\n" + "\n".join(log))
    created.discard(path)
    return {"log": "\n".join(filter(None, log))}


def discard(data):
    path = work_dir(data.get("dir", ""))
    if path in created:
        shutil.rmtree(path, ignore_errors=True)
        created.discard(path)
    return {}


class Handler(BaseHTTPRequestHandler):
    def send(self, code, body, ctype="application/json; charset=utf-8"):
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            self.send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif url.path == "/api/categories":
            self.send(200, categories())
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        if self.headers.get("Origin") not in ORIGINS:
            return self.send(403, {"error": "forbidden"})
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        try:
            if url.path == "/api/upload":
                q = parse_qs(url.query)
                path = work_dir(q["dir"][0])
                name = q["name"][0]
                if path not in created or not FILE_RE.match(name):
                    raise ValueError("アップロード先が不正です")
                with open(path / name, "wb") as f:
                    remaining = length
                    while remaining > 0:
                        chunk = self.rfile.read(min(1 << 20, remaining))
                        if not chunk:
                            break
                        f.write(chunk)
                        remaining -= len(chunk)
                return self.send(200, {})
            data = json.loads(self.rfile.read(length) or b"{}")
            handler = {"/api/create": create_work, "/api/publish": publish, "/api/discard": discard}.get(url.path)
            if not handler:
                return self.send(404, {"error": "not found"})
            self.send(200, handler(data))
        except (ValueError, KeyError) as e:
            self.send(400, {"error": str(e)})

    def log_message(self, fmt, *args):
        pass


PAGE = r"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>作品を追加</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 760px; margin: 32px auto; padding: 0 16px; color: #222; background: #fafafa; }
  h1 { font-size: 20px; }
  label { display: block; margin: 16px 0 4px; font-weight: 600; font-size: 14px; }
  input[type=text], select, textarea { width: 100%; box-sizing: border-box; padding: 8px; font: inherit; border: 1px solid #ccc; border-radius: 6px; background: #fff; }
  textarea { height: 72px; }
  #drop { margin-top: 16px; padding: 32px; border: 2px dashed #aaa; border-radius: 8px; text-align: center; color: #666; cursor: pointer; background: #fff; }
  #drop.over { border-color: #333; background: #eee; }
  .item { display: grid; grid-template-columns: 120px 1fr auto; gap: 10px; align-items: start; margin-top: 10px; padding: 10px; border: 1px solid #ddd; border-radius: 8px; background: #fff; }
  .item img, .item video { width: 120px; aspect-ratio: 16/9; object-fit: contain; background: #000; border-radius: 4px; }
  .item .name { font-size: 13px; color: #666; margin-bottom: 6px; word-break: break-all; }
  .item input[type=text] { margin-bottom: 6px; padding: 6px; font-size: 13px; }
  .item .btns { display: flex; flex-direction: column; gap: 4px; }
  .item .btns button { padding: 2px 8px; }
  #push { margin-top: 24px; padding: 10px 32px; font-size: 16px; font-weight: 600; border: 0; border-radius: 8px; background: #222; color: #fff; cursor: pointer; }
  #push:disabled { background: #999; cursor: default; }
  #log { white-space: pre-wrap; font-size: 13px; background: #fff; border: 1px solid #ddd; border-radius: 6px; padding: 10px; margin-top: 16px; }
  #log:empty { display: none; }
  .err { color: #b00; }
</style>
</head>
<body>
<h1>作品を追加</h1>

<label for="cat">カテゴリ</label>
<select id="cat"></select>

<label for="slug">フォルダ名（半角英小文字・数字・ハイフン）</label>
<input id="slug" type="text" placeholder="例: newworld">

<label for="caption">キャプション（複数行可）</label>
<textarea id="caption"></textarea>

<div id="drop">ここに画像（jpg / png）・動画（mp4）をドロップ<br><small>クリックで選択も可。並び順＝表示順</small></div>
<input id="picker" type="file" multiple accept=".jpg,.jpeg,.png,.mp4" hidden>
<div id="list"></div>

<button id="push">Push</button>
<div id="log"></div>

<script>
const $ = (id) => document.getElementById(id);
let items = [];        // {file, url, title, shape, preview}  shape: "" (16:9) | "square" | "vertical"
let pendingDir = null; // コミット済みで push だけ失敗した作品（再 Push 用）

fetch("/api/categories").then(r => r.json()).then(cats => {
  $("cat").innerHTML = cats.map(c => `<option value="${c.dir}">${c.label}</option>`).join("");
});

// 保存時のファイル名を決める（動画は video.mp4、画像は1枚なら image、複数なら image-1, image-2…）
function names() {
  const imgs = items.filter(it => !isVideo(it.file));
  let n = 0;
  return items.map(it => {
    if (isVideo(it.file)) return "video.mp4";
    const ext = it.file.name.toLowerCase().endsWith(".png") ? "png" : "jpg";
    return imgs.length === 1 ? `image.${ext}` : `image-${++n}.${ext}`;
  });
}
const isVideo = (f) => f.name.toLowerCase().endsWith(".mp4");

function add(files) {
  for (const file of files) {
    if (!/\.(jpe?g|png|mp4)$/i.test(file.name)) { log(`対応していない形式です: ${file.name}`, true); continue; }
    if (isVideo(file) && items.some(it => isVideo(it.file))) { log("動画は1作品につき1本までです", true); continue; }
    items.push({ file, url: "", title: "", shape: "", preview: URL.createObjectURL(file) });
  }
  render();
}

function render() {
  const ns = names();
  $("list").innerHTML = "";
  items.forEach((it, i) => {
    const el = document.createElement("div");
    el.className = "item";
    el.innerHTML = `
      ${isVideo(it.file) ? `<video src="${it.preview}" muted loop autoplay></video>` : `<img src="${it.preview}">`}
      <div>
        <div class="name">${it.file.name} → <b>${ns[i]}</b></div>
        <input type="text" data-k="url" placeholder="リンク URL（任意）">
        <input type="text" data-k="title" placeholder="リンクの見出し（任意。省略時「作品リリースページ」）">
        <select data-k="shape" style="width:auto;padding:4px;font-size:13px">
          <option value="">横長（16:9）</option>
          <option value="square">正方形（1:1）</option>
          <option value="vertical">縦長（8:9）</option>
        </select>
      </div>
      <div class="btns">
        <button data-a="up" title="上へ">↑</button>
        <button data-a="down" title="下へ">↓</button>
        <button data-a="del" title="削除">✕</button>
      </div>`;
    el.querySelector('[data-k=url]').value = it.url;
    el.querySelector('[data-k=title]').value = it.title;
    el.querySelector('[data-k=shape]').value = it.shape;
    el.oninput = (e) => { const k = e.target.dataset.k; if (k) it[k] = e.target.value; };
    el.onclick = (e) => {
      const a = e.target.dataset.a;
      if (a === "up" && i > 0) [items[i - 1], items[i]] = [items[i], items[i - 1]];
      else if (a === "down" && i < items.length - 1) [items[i + 1], items[i]] = [items[i], items[i + 1]];
      else if (a === "del") { URL.revokeObjectURL(it.preview); items.splice(i, 1); }
      else return;
      render();
    };
    $("list").appendChild(el);
  });
}

const drop = $("drop");
drop.onclick = () => $("picker").click();
$("picker").onchange = (e) => { add(e.target.files); e.target.value = ""; };
drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); add(e.dataTransfer.files); };
window.ondragover = window.ondrop = (e) => e.preventDefault(); // 枠外ドロップでページ遷移しないように

function log(msg, err = false) {
  const line = document.createElement("div");
  if (err) line.className = "err";
  line.textContent = msg;
  $("log").appendChild(line);
}

// 横画像が 16:9 でなければ黒帯で 16:9 にパディングする（元解像度は保ったまま、足りない方向に帯を足す）
async function pad16x9(file, name) {
  const img = await createImageBitmap(file);
  const w = img.width, h = img.height, r = w / h, target = 16 / 9;
  if (Math.abs(r - target) / target < 0.01) return file;
  const W = r > target ? w : Math.round(h * target);
  const H = r > target ? Math.round(w / target) : h;
  const c = document.createElement("canvas");
  c.width = W; c.height = H;
  const g = c.getContext("2d");
  g.fillStyle = "#000";
  g.fillRect(0, 0, W, H);
  g.drawImage(img, Math.round((W - w) / 2), Math.round((H - h) / 2));
  img.close();
  log(`黒帯を付加: ${name}（${w}×${h} → ${W}×${H}）`);
  return new Promise(res => c.toBlob(res, name.endsWith(".png") ? "image/png" : "image/jpeg", 0.95));
}

async function post(path, body, raw = false) {
  const r = await fetch(path, { method: "POST", body: raw ? body : JSON.stringify(body) });
  const data = await r.json();
  if (!r.ok) throw new Error(data.error);
  return data;
}

$("push").onclick = async () => {
  $("push").disabled = true;
  $("log").innerHTML = "";
  let dir = pendingDir;
  try {
    if (!dir) {
      const ns = names();
      const media = items.map((it, i) => ({ file: ns[i], url: it.url, title: it.title, shape: it.shape }));
      dir = (await post("/api/create", { category: $("cat").value, slug: $("slug").value, caption: $("caption").value, media })).dir;
      try {
        for (let i = 0; i < items.length; i++) {
          const it = items[i];
          const body = isVideo(it.file) || it.shape ? it.file : await pad16x9(it.file, ns[i]);
          log(`アップロード中: ${ns[i]}`);
          await post(`/api/upload?dir=${encodeURIComponent(dir)}&name=${ns[i]}`, body, true);
        }
      } catch (e) {
        await post("/api/discard", { dir });
        throw e;
      }
    }
    log("ビルド・コミット・push 中…");
    pendingDir = dir;
    const res = await post("/api/publish", { dir });
    pendingDir = null;
    log(res.log);
    log(`完了: works/${dir} を push しました。数分で公開サイトに反映されます。`);
    items.forEach(it => URL.revokeObjectURL(it.preview));
    items = [];
    $("slug").value = $("caption").value = "";
    render();
  } catch (e) {
    log(e.message, true);
  } finally {
    $("push").disabled = false;
  }
};
</script>
</body>
</html>
"""


def main():
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print("既に起動しています。ブラウザで開きます。")
        webbrowser.open(url)
        return
    print(f"編集ツールを起動しました: {url}")
    print("このウィンドウを閉じると終了します。")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
