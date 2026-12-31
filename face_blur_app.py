#!/usr/bin/env python3
"""かお消し app: review face tracks and render, without a terminal.

Double-clicking the .app starts this server and opens the browser.
Projects are review folders (containing review.json) found under the
known work folder; each project page toggles blur / no-blur per track,
saves every change immediately, and renders on button press.
"""

import importlib.util
import json
import shutil
import os
import subprocess
import sys
import threading
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "0.5.0"
PORT = int(os.environ.get("KAOKESHI_PORT", "8767"))
IN_APP = os.environ.get("KAOKESHI_IN_APP") == "1"

render_state = {"running": False, "log": [], "done": None, "proc": None,
                "video": None}
render_lock = threading.Lock()


FROZEN = bool(getattr(sys, "frozen", False))
if os.environ.get("KAOKESHI_HOME"):
    DATA_DIR = os.environ["KAOKESHI_HOME"]
elif FROZEN:
    DATA_DIR = os.path.expanduser("~/Library/Application Support/かお消し")
else:
    DATA_DIR = HERE
DEFAULT_PROJECTS_DIR = os.path.join(DATA_DIR, "projects")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
RELEASES_API = "https://api.github.com/repos/ihsorihemuk52967828/kaokeshi/releases/latest"
RELEASES_PAGE = "https://github.com/ihsorihemuk52967828/kaokeshi/releases/latest"
update_state = {"latest": None, "checked": False}
update_lock = threading.Lock()


def load_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        pass
    # 旧版（~/face-blur-rotate/settings.json）から作業場所を引き継ぐ
    legacy = os.path.expanduser("~/face-blur-rotate/settings.json")
    if FROZEN and os.path.isfile(legacy):
        try:
            with open(legacy, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            pass
    return {}


def save_settings(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(SETTINGS_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


def _version_parts(v):
    parts = []
    for piece in str(v).lstrip("v").split("."):
        digits = "".join(c for c in piece if c.isdigit())
        parts.append(int(digits) if digits else 0)
    return parts


def is_newer_version(latest, current):
    a, b = _version_parts(latest), _version_parts(current)
    a += [0] * (len(b) - len(a)); b += [0] * (len(a) - len(b))
    return a > b


def fetch_latest_release():
    try:
        req = urllib.request.Request(RELEASES_API, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"kaokeshi/{VERSION}"})
        with urllib.request.urlopen(req, timeout=10) as res:
            data = json.load(res)
        tag = data.get("tag_name", "")
        return {"version": tag.lstrip("v"), "url": data.get("html_url") or RELEASES_PAGE}
    except Exception:
        return None


def start_update_check():
    if os.environ.get("KAOKESHI_UPDATE_CHECK") == "0":
        return
    if not load_settings().get("check_updates", True):
        return
    def run():
        latest = fetch_latest_release()
        with update_lock:
            update_state["latest"] = latest
            update_state["checked"] = True
    threading.Thread(target=run, daemon=True).start()


def update_status(manual=False):
    settings = load_settings()
    with update_lock:
        latest, checked = update_state["latest"], update_state["checked"]
    if manual and not checked:
        latest = fetch_latest_release()
        with update_lock:
            update_state["latest"], update_state["checked"] = latest, True
        checked = True
    available = bool(latest and is_newer_version(latest["version"], VERSION)
                     and latest["version"] != settings.get("skipped_update_version"))
    return {"current": VERSION, "checked": checked,
            "latest": latest["version"] if latest else None,
            "url": latest["url"] if latest else RELEASES_PAGE,
            "available": available,
            "check_updates": bool(settings.get("check_updates", True))}


def child_cmd(script, args):
    if FROZEN:
        return [sys.executable, "--child", script] + list(args)
    return [sys.executable, os.path.join(HERE, script)] + list(args)


def find_tool(name):
    if name == "ffmpeg":
        try:
            import imageio_ffmpeg
            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and os.path.isfile(exe):
                return exe
        except Exception:
            pass
    found = shutil.which(name)
    if found:
        return found
    for base in ("/opt/homebrew/bin", "/usr/local/bin"):
        cand = os.path.join(base, name)
        if os.path.isfile(cand):
            return cand
    return None


def choose_path(kind, prompt):
    """フォルダ／ファイルを選ぶダイアログを開き、選んだ道筋を返す。

    osascript の choose folder は英語表示になるため、日本語
    ローカライズのある「かお消し.app」同梱の補助プログラムで開く。
    見つからない場合だけ osascript へ戻る。取り消しは None。
    """
    helpers = [
        os.path.join(os.path.dirname(sys.executable), "choose-path"),
        "/Applications/かお消し.app/Contents/MacOS/choose-path",
        os.path.join(HERE, "かお消し.app", "Contents", "MacOS", "choose-path"),
    ]
    for helper in helpers:
        if os.path.isfile(helper) and os.access(helper, os.X_OK):
            proc = subprocess.run([helper, kind, prompt],
                                  capture_output=True, text=True)
            chosen = proc.stdout.strip()
            if proc.returncode == 0 and chosen:
                return chosen
            return None
    what = "folder" if kind == "folder" else "file"
    script = f'POSIX path of (choose {what} with prompt "{prompt}")'
    proc = subprocess.run(["osascript", "-e", script],
                          capture_output=True, text=True)
    chosen = proc.stdout.strip()
    if proc.returncode == 0 and chosen:
        return chosen
    return None


def projects_dir():
    chosen = load_settings().get("projects_dir")
    return chosen or DEFAULT_PROJECTS_DIR


def projects():
    found = []
    for base in (projects_dir(),):
        if os.path.isdir(base):
            for name in sorted(os.listdir(base)):
                path = os.path.join(base, name)
                if os.path.isfile(os.path.join(path, "review.json")):
                    found.append((name, path))
    return found


def output_path(name, review, review_dir=None):
    if review_dir and os.path.dirname(review_dir) == projects_dir():
        # new videos: finished file goes beside the original video
        parent = os.path.dirname(review["input"])
    elif review_dir:
        parent = os.path.dirname(review_dir)
    else:
        parent = projects_dir()
    stem = os.path.splitext(os.path.basename(review["input"]))[0]
    filename = f"{stem}_顔ぼかし.mp4"
    return os.path.join(parent, filename)


HOME = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><title>かお消し</title>
<style>:root{color-scheme:light}body{font-family:sans-serif;margin:24px;background:#f4f4f4;color:#111}button{font-size:20px;padding:12px 24px;margin:8px;cursor:pointer;background:#fff;color:#111;border:2px solid #888;border-radius:6px}pre{background:#111;color:#eee;padding:10px;max-height:240px;overflow:auto;white-space:pre-wrap}#banner{font-size:20px;font-weight:bold;padding:10px;display:none}</style>
</head><body>
<h1>かお消し</h1>
<p>映像の顔をぼかす道具（バージョン __VERSION__）</p>
<p id="setup"></p>
<div id="updateBanner" style="display:none;background:#d6eaf8;padding:10px;font-size:18px"></div>
<p><button onclick="checkUpdate()">新しい版を確認</button> <span id="updateMsg"></span></p>
<p>1. 作業ファイルの場所：<span id="workDir">読み込み中</span><br>
<button onclick="chooseWorkDir()">作業ファイルの場所を選ぶ</button>
<button onclick="resetWorkDir()">既定の場所に戻す</button></p>
<p>2. 新しい作業を始める<br>
<button id="newBtn" onclick="newVideo()">新しい作業を始める（映像ファイルを選ぶ）</button>
<button id="cancelBtn" onclick="cancelJob()" disabled>検出を中止</button></p>
<div id="banner"></div>
<pre id="log" style="display:none"></pre>
<p>3. 作業を継続する</p>
<div id="list"></div>
<p id="quitRow"><button onclick="fetch('/api/quit',{method:'POST'}).then(()=>document.body.innerHTML='<h1>終了しました</h1><p>このタブを閉じてください。</p>')">アプリを終了</button></p>
<script>
function showWorkDir(){
  fetch('/api/settings').then(r=>{if(!r.ok)throw new Error(r.status);return r.json();}).then(d=>{
    document.getElementById('workDir').textContent=d.projects_dir+(d.is_default?'（既定）':'');
    const missing=[];
    if(!d.ffmpeg)missing.push('ffmpeg');
    if(!d.deface)missing.push('deface（顔検出）');
    document.getElementById('setup').textContent=missing.length?
      '不足している道具: '+missing.join('、')+'。導入が必要です。':
      '道具の準備: できています。';
  }).catch(()=>{
    document.getElementById('workDir').textContent='読み取れませんでした。「アプリを終了」を押して、「かお消し」を開き直してください。';
  });
}

const inApp = !!(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.choosePath);
if(inApp){const q=document.getElementById('quitRow'); if(q)q.style.display='none';}
window.__chooseWaiters={};
window.__chooseDone=function(token,path){const w=window.__chooseWaiters[token]; if(w){delete window.__chooseWaiters[token]; w(path);}};
function choosePathNative(kind,prompt){
  return new Promise(resolve=>{
    const token='t'+Date.now()+Math.random().toString(36).slice(2);
    window.__chooseWaiters[token]=resolve;
    window.webkit.messageHandlers.choosePath.postMessage({token:token,kind:kind,prompt:prompt});
  });
}
async function postChoose(url,kind,prompt){
  if(inApp){
    const path=await choosePathNative(kind,prompt);
    if(!path)return {ok:false,reason:'cancelled'};
    const res=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:path})});
    return res.json();
  }
  const res=await fetch(url,{method:'POST'});
  return res.json();
}
showWorkDir();
function renderUpdate(d){
  const b=document.getElementById('updateBanner');
  if(d.available){b.style.display='block';
    b.innerHTML='新しい版 '+d.latest+' があります。 <a href="'+d.url+'" target="_blank">配布ページを開く</a> '+
    '<button onclick="updateAction(\\'skip\\')">この版は知らせない</button>'+
    '<button onclick="updateAction(\\'disable\\')">起動時の確認を止める</button>';
  }else b.style.display='none';
}
async function updateAction(a){
  const d=await (await fetch('/api/update-check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:a})})).json();
  renderUpdate(d);
}
async function checkUpdate(){
  const m=document.getElementById('updateMsg');m.textContent='確認しています…';
  const d=await (await fetch('/api/update-check',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'check'})})).json();
  renderUpdate(d);
  m.textContent=d.available?'':(d.latest?'最新版です。':'確認できませんでした。接続を確認してください。');
}
fetch('/api/update-check').then(r=>r.json()).then(renderUpdate).catch(()=>{});
fetch('/api/render/status').then(r=>r.json()).then(st=>{
  if(st.running){
    document.getElementById('cancelBtn').disabled=false;
    const banner=document.getElementById('banner');
    banner.style.display='block';banner.style.background='#f9e79f';
    banner.textContent=(st.video?'「'+st.video+'」の':'')+'検出または書き出しが実行中です。';
    pollJob();
  }
});
async function chooseWorkDir(){
  const data=await postChoose('/api/choose-work-dir','folder','作業ファイルの場所を選んでください');
  if(data.ok){showWorkDir();location.reload();}
}
async function resetWorkDir(){
  await fetch('/api/reset-work-dir',{method:'POST'});
  showWorkDir();location.reload();
}
fetch('/api/projects').then(r=>{if(!r.ok)throw new Error(r.status);return r.json();}).then(names=>{
  const list=document.getElementById('list');
  if(!names.length)list.innerHTML='<p>作業ファイルはまだありません。「新しい作業を始める」から始めてください。</p>';
  for(const n of names){
    const b=document.createElement('button');
    b.textContent=n.replace('確認','')+' の確認を開く';
    b.onclick=()=>location.href='/project/'+encodeURIComponent(n);
    list.appendChild(b);
  }
}).catch(()=>{
  document.getElementById('list').innerHTML='<p>作業ファイルを読み取れませんでした。「アプリを終了」を押して、「かお消し」を開き直してください。</p>';
});
async function newVideo(){
  document.getElementById('newBtn').disabled=true;
  const data=await postChoose('/api/new-video','file','顔をぼかす映像ファイルを選んでください');
  if(!data.ok){
    document.getElementById('newBtn').disabled=false;
    if(data.reason==='running')alert('検出または書き出しが実行中です。終わるまで待つか、「検出を中止」を押してください。');else if(data.reason!=='cancelled')alert('始められませんでした: '+(data.reason||''));
    return;
  }
  document.getElementById('cancelBtn').disabled=false;
  const banner=document.getElementById('banner');
  banner.style.display='block';banner.style.background='#f9e79f';
  banner.textContent='「'+(data.video||'')+'」の顔を検出しています。映像の長さによって数分から数十分かかります。終わるまでお待ちください。';
  pollJob();
}
async function cancelJob(){await fetch('/api/render/cancel',{method:'POST'});}
async function pollJob(){
  const st=await (await fetch('/api/render/status')).json();
  const log=document.getElementById('log');
  log.style.display='block';log.textContent=st.log.join(String.fromCharCode(10));log.scrollTop=log.scrollHeight;
  if(st.running){
    const b=document.getElementById('banner');
    b.style.display='block';b.style.background='#f9e79f';
    b.textContent='「'+(st.video||'')+'」の顔を検出しています。映像の長さによって数分から数十分かかります。終わるまでお待ちください。';
    setTimeout(pollJob,1000);return;
  }
  document.getElementById('newBtn').disabled=false;
  document.getElementById('cancelBtn').disabled=true;
  const banner=document.getElementById('banner');
  banner.style.display='block';
  if(st.done==='ok'&&st.project){
    banner.style.background='#abebc6';
    banner.textContent='「'+(st.video||'')+'」の検出が終わりました。 ';
    const b=document.createElement('button');
    b.textContent='確認を開く';
    b.onclick=()=>location.href='/project/'+encodeURIComponent(st.project);
    banner.appendChild(b);
  }else if(st.done==='cancelled'){
    banner.style.background='#f5cba7';banner.textContent='「'+(st.video||'')+'」の検出を中止しました。';
  }else{
    banner.style.background='#f5b7b1';banner.textContent='「'+(st.video||'')+'」の検出に失敗しました。下の記録を確認してください。';
  }
}
</script></body></html>
"""

PROJECT = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><title>かお消し</title>
<style>
:root{color-scheme:light}body{font-family:sans-serif;margin:16px;background:#f4f4f4;color:#111}
header{position:sticky;top:0;background:#fff;padding:10px;border:1px solid #ccc;z-index:2}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:14px;margin-top:14px}
.card{background:#fff;border:3px solid #bbb;padding:8px}
.card.blur{border-color:#c0392b}.card.noblur{border-color:#27ae60}
.card img.preview{width:100%}.card img.crop{width:120px;height:120px;object-fit:cover;float:right}
button{font-size:18px;padding:8px 18px;margin:4px;cursor:pointer;background:#fff;color:#111;border:2px solid #888;border-radius:6px}
select{font-size:18px;padding:8px 12px;margin:4px;background:#fff;color:#111;border:2px solid #888;border-radius:6px}
button.on-blur{background:#c0392b;color:#fff}button.on-noblur{background:#27ae60;color:#fff}
#renderBtn{font-size:22px;font-weight:bold;background:#2c3e50;color:#fff;padding:12px 28px}
#banner{font-size:20px;font-weight:bold;padding:10px;display:none}
.meta{color:#444;font-size:14px}
pre{background:#111;color:#eee;padding:10px;max-height:200px;overflow:auto;white-space:pre-wrap}
</style></head><body>
<header>
<h2 style="margin:4px 0" id="title"></h2>
<p style="margin:2px 0">かお消し（バージョン __VERSION__）</p>
<p style="margin:6px 0"><b>次にすること：</b>赤枠がご自身の顔のカードは「ぼかさない」、他の方の顔は「ぼかす」にしてください。変更はその都度自動で保存されます。終わったら下の「この決定で映像を作る」を押してください。</p>
<div id="counts"></div>
<div>表示：
<button onclick="setFilter('all')">すべて</button>
<button onclick="setFilter('blur')">ぼかす</button>
<button onclick="setFilter('noblur')">ぼかさない</button>
<button onclick="setFilter('borderline')">境界のみ</button>
<span id="saved"></span></div>
<div style="margin-top:8px">
<label>隠し方：<select id="styleSel"><option value="blur">ぼかし</option><option value="mosaic">モザイク</option><option value="black">黒塗り</option></select></label>
<button id="renderBtn" onclick="startRender()">この決定で映像を作る</button>
<button id="cancelBtn" onclick="cancelRender()" disabled>書き出しを中止</button>
<button onclick="location.href='/'">映像の選択へ戻る</button>
<button id="openBtn" onclick="openOutput()" disabled>映像ファイルを開く</button>
<button onclick="openFolder()">フォルダを開く</button>
<button id="quitBtn" onclick="if(confirm('アプリを終了しますか。決定は保存されています。'))fetch('/api/quit',{method:'POST'}).then(()=>document.body.innerHTML='<h1>終了しました</h1><p>このタブを閉じてください。</p>')">アプリを終了</button>
</div>
<div id="banner"></div>
<pre id="log" style="display:none"></pre>
</header>
<div class="grid" id="grid"></div>
<script>
const name=decodeURIComponent(location.pathname.split('/').pop());
if(window.webkit&&window.webkit.messageHandlers&&window.webkit.messageHandlers.choosePath){document.getElementById('quitBtn').style.display='none';}
document.getElementById('title').textContent=name.replace('確認','')+' の確認（かお消し）';
let tracks=[],decisions={},filter='all';
function fmt(s){const m=Math.floor(s/60),r=(s%60).toFixed(1).padStart(4,'0');return m+':'+r;}
function render(){
  const grid=document.getElementById('grid');grid.innerHTML='';
  let nb=0,nn=0;
  for(const t of tracks){
    const blur=decisions[t.track];
    if(blur)nb++;else nn++;
    if(filter==='blur'&&!blur)continue;
    if(filter==='noblur'&&blur)continue;
    if(filter==='borderline'&&t.default_blur)continue;
    const card=document.createElement('div');
    card.className='card '+(blur?'blur':'noblur');
    card.innerHTML=`<img class="crop" src="/img/${encodeURIComponent(name)}/${t.crop.split('/').pop()}">
      <div class="meta">追跡 ${t.track}<br>${fmt(t.first_s)} - ${fmt(t.last_s)}<br>
      検出 ${t.dets} 回 / 平均 ${t.mean_score} / 最大 ${t.max_score}<br>
      ${t.default_blur?'自動判定: ぼかす':'自動判定: 外した（境界）'}</div>
      <img class="preview" src="/img/${encodeURIComponent(name)}/${t.preview.split('/').pop()}">
      <div>
      <button class="${blur?'on-blur':''}" onclick="setDec(${t.track},true)">ぼかす</button>
      <button class="${!blur?'on-noblur':''}" onclick="setDec(${t.track},false)">ぼかさない</button>
      </div>`;
    grid.appendChild(card);
  }
  document.getElementById('counts').textContent=`全 ${tracks.length} 件 / ぼかす ${nb} 件 / ぼかさない ${nn} 件`;
}
async function setDec(id,blur){
  decisions[id]=blur;render();
  const res=await fetch('/api/'+encodeURIComponent(name)+'/decisions',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify(decisions)});
  document.getElementById('saved').textContent=res.ok?'保存しました '+new Date().toLocaleTimeString():'保存に失敗しました';
}
function setFilter(f){filter=f;render();}
async function startRender(){
  document.getElementById('renderBtn').disabled=true;
  document.getElementById('cancelBtn').disabled=false;
  const banner=document.getElementById('banner');
  banner.style.display='block';banner.style.background='#f9e79f';
  banner.textContent='書き出し中です。終わるまでお待ちください。';
  await fetch('/api/'+encodeURIComponent(name)+'/render?style='+document.getElementById('styleSel').value,{method:'POST'});
  poll();
}
async function openOutput(){
  await fetch('/api/'+encodeURIComponent(name)+'/open',{method:'POST'});
}
async function openFolder(){
  await fetch('/api/'+encodeURIComponent(name)+'/open-folder',{method:'POST'});
}
async function cancelRender(){
  await fetch('/api/render/cancel',{method:'POST'});
}
async function poll(){
  const st=await (await fetch('/api/render/status')).json();
  const log=document.getElementById('log');
  log.style.display='block';log.textContent=st.log.join(String.fromCharCode(10));log.scrollTop=log.scrollHeight;
  if(st.running){setTimeout(poll,1000);return;}
  document.getElementById('renderBtn').disabled=false;
  document.getElementById('cancelBtn').disabled=true;
  const banner=document.getElementById('banner');
  banner.style.display='block';
  if(st.done==='ok'){document.getElementById('openBtn').disabled=false;banner.style.background='#abebc6';banner.textContent='完成しました。映像を開いて、顔がぼけているか確認してください。';}
  else if(st.done==='cancelled'){banner.style.background='#f5cba7';banner.textContent='書き出しを中止しました。決定は保存されています。';}
  else{banner.style.background='#f5b7b1';banner.textContent='書き出しに失敗しました。下の記録を確認してください。';}
}
fetch('/api/'+encodeURIComponent(name)+'/tracks').then(r=>r.json()).then(data=>{
  tracks=data.tracks;
  for(const t of tracks)decisions[t.track]=t.default_blur;
  if(data.decisions)for(const k in data.decisions)decisions[k]=data.decisions[k];
  render();
  if(data.output_exists)document.getElementById('openBtn').disabled=false;
});
</script></body></html>
"""


def run_render(name, review_dir, review, style="blur"):
    out = output_path(name, review, review_dir)
    cmd = child_cmd("face_review.py",
                    ["render", review_dir, "-o", out, "--style", style])
    with render_lock:
        render_state.update(running=True, done=None,
                            video=os.path.basename(review["input"]),
                            log=[f"映像: {review['input']}",
                                 f"書き出し先: {out}"])
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    with render_lock:
        render_state["proc"] = proc
    for line in proc.stdout:
        line = line.rstrip()
        if "it/s]" in line or "s/it]" in line:
            with render_lock:
                if render_state["log"] and "%|" in render_state["log"][-1]:
                    render_state["log"][-1] = line
                else:
                    render_state["log"].append(line)
        elif line:
            with render_lock:
                render_state["log"].append(line)
    proc.wait()
    with render_lock:
        render_state["running"] = False
        render_state["proc"] = None
        if render_state.get("cancelled"):
            render_state["done"] = "cancelled"
            render_state["cancelled"] = False
        else:
            render_state["done"] = "ok" if proc.returncode == 0 else "error"


def probe_fps(video):
    try:
        out = subprocess.run(
            [find_tool("ffprobe") or "ffprobe", "-v", "error", "-select_streams",
             "v:0", "-show_entries", "stream=r_frame_rate", "-of",
             "csv=p=0", video], capture_output=True, text=True, timeout=30)
        num, den = out.stdout.strip().split("/")
        return float(num) / float(den)
    except Exception:
        return 29.97


def run_new_video(video):
    with render_lock:
        render_state.update(running=True, done=None, project=None,
                            video=os.path.basename(video),
                            log=[f"選んだファイル: {os.path.basename(video)}",
                                 f"場所: {os.path.dirname(video)}",
                                 "顔を検出しています…"])
    try:
        _run_new_video(video)
    except Exception as exc:
        import traceback
        with render_lock:
            render_state["log"].append(traceback.format_exc())
            render_state["running"] = False
            render_state["proc"] = None
            render_state["done"] = "error"


def _run_new_video(video):
    stem = os.path.splitext(os.path.basename(video))[0]
    name = f"{stem}確認"
    review_dir = os.path.join(projects_dir(), name)
    os.makedirs(review_dir, exist_ok=True)
    cache = os.path.join(review_dir, "検出記録.json")
    steps = [
        child_cmd("rotate_deface_v2.py",
                  ["--detect-only", "--cache", cache, video]),
        child_cmd("face_review.py",
                  ["prepare", video, "--cache", cache, "--out-dir", review_dir,
                   "--fps", str(probe_fps(video)),
                   "--ffmpeg", find_tool("ffmpeg") or "ffmpeg"]),
    ]
    ok = True
    for cmd in steps:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        with render_lock:
            render_state["proc"] = proc
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            with render_lock:
                if "%|" in line and render_state["log"] and "%|" in render_state["log"][-1]:
                    render_state["log"][-1] = line
                else:
                    render_state["log"].append(line)
        proc.wait()
        if proc.returncode != 0:
            ok = False
            break
    with render_lock:
        render_state["running"] = False
        render_state["proc"] = None
        if render_state.get("cancelled"):
            render_state["done"] = "cancelled"
            render_state["cancelled"] = False
        elif ok:
            render_state["done"] = "ok"
            render_state["project"] = name
        else:
            render_state["done"] = "error"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_body(self, body, content_type):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _posted_path(self):
        length = int(self.headers.get("Content-Length", 0))
        if not length:
            return None
        try:
            return json.loads(self.rfile.read(length) or b"{}").get("path")
        except ValueError:
            return None

    def project_dir(self, name):
        for proj_name, path in projects():
            if proj_name == name:
                return path
        return None

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path == "/":
            self.send_body(HOME.replace("__VERSION__", VERSION), "text/html; charset=utf-8")
        elif path == "/api/projects":
            self.send_body(json.dumps([n for n, _ in projects()],
                                      ensure_ascii=False),
                           "application/json; charset=utf-8")
        elif path.startswith("/project/"):
            self.send_body(PROJECT.replace("__VERSION__", VERSION), "text/html; charset=utf-8")
        elif path == "/api/settings":
            current = projects_dir()
            self.send_body(json.dumps(
                {"projects_dir": current,
                 "is_default": current == DEFAULT_PROJECTS_DIR,
                 "ffmpeg": bool(find_tool("ffmpeg")),
                 "deface": importlib.util.find_spec("deface") is not None},
                ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/api/update-check":
            self.send_body(json.dumps(update_status(), ensure_ascii=False),
                           "application/json; charset=utf-8")
        elif path == "/api/render/status":
            with render_lock:
                log = render_state["log"]
                shown = log if len(log) <= 30 else log[:2] + ["…"] + log[-27:]
                state = {"running": render_state["running"],
                         "log": shown,
                         "done": render_state["done"],
                         "video": render_state.get("video"),
                         "project": render_state.get("project")}
            self.send_body(json.dumps(state, ensure_ascii=False),
                           "application/json; charset=utf-8")
        elif path.startswith("/api/") and path.endswith("/tracks"):
            name = path.split("/")[2]
            review_dir = self.project_dir(name)
            if not review_dir:
                self.send_error(404)
                return
            with open(os.path.join(review_dir, "review.json"),
                      encoding="utf-8") as fh:
                data = json.load(fh)
            data["output_exists"] = os.path.isfile(
                output_path(name, data, review_dir))
            decisions_path = os.path.join(review_dir, "decisions.json")
            if os.path.exists(decisions_path):
                with open(decisions_path, encoding="utf-8") as fh:
                    data["decisions"] = json.load(fh)
            self.send_body(json.dumps(data, ensure_ascii=False),
                           "application/json; charset=utf-8")
        elif path.startswith("/img/"):
            parts = path.split("/")
            review_dir = self.project_dir(parts[2])
            if not review_dir:
                self.send_error(404)
                return
            img_path = os.path.join(review_dir, "img", parts[3])
            if os.path.isfile(img_path):
                with open(img_path, "rb") as fh:
                    self.send_body(fh.read(), "image/jpeg")
            else:
                self.send_error(404)
        else:
            self.send_error(404)

    def do_POST(self):
        path = unquote(urlparse(self.path).path)
        if path == "/api/quit":
            self.send_body('{"ok": true}', "application/json")
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return
        if path == "/api/settings":
            current = projects_dir()
            self.send_body(json.dumps(
                {"projects_dir": current,
                 "is_default": current == DEFAULT_PROJECTS_DIR,
                 "ffmpeg": bool(find_tool("ffmpeg")),
                 "deface": importlib.util.find_spec("deface") is not None},
                ensure_ascii=False), "application/json")
            return
        if path == "/api/choose-work-dir":
            chosen = self._posted_path() or choose_path("folder", "作業ファイルの場所を選んでください")
            if not chosen:
                self.send_body('{"ok": false}', "application/json")
                return
            data = load_settings(); data["projects_dir"] = chosen
            save_settings(data)
            self.send_body('{"ok": true}', "application/json")
            return
        if path == "/api/reset-work-dir":
            data = load_settings(); data.pop("projects_dir", None)
            save_settings(data)
            self.send_body('{"ok": true}', "application/json")
            return
        if path == "/api/update-check":
            length = int(self.headers.get("Content-Length", 0))
            action = json.loads(self.rfile.read(length) or b"{}").get("action")
            if action in ("skip", "disable", "enable"):
                data = load_settings()
                if action == "skip":
                    with update_lock:
                        latest = update_state["latest"]
                    if latest:
                        data["skipped_update_version"] = latest["version"]
                elif action == "disable":
                    data["check_updates"] = False
                else:
                    data["check_updates"] = True
                save_settings(data)
            self.send_body(json.dumps(
                update_status(manual=(action == "check")),
                ensure_ascii=False), "application/json; charset=utf-8")
            return
        if path == "/api/new-video":
            with render_lock:
                proc = render_state.get("proc")
                if render_state["running"] and proc is not None \
                        and proc.poll() is not None:
                    render_state["running"] = False
                if render_state["running"]:
                    self.send_body('{"ok": false, "reason": "running"}',
                                   "application/json")
                    return
            video = self._posted_path() or choose_path("file", "顔をぼかす映像ファイルを選んでください")
            if not video:
                self.send_body('{"ok": false, "reason": "cancelled"}',
                               "application/json")
                return
            threading.Thread(target=run_new_video, args=(video,),
                             daemon=True).start()
            self.send_body(json.dumps(
                {"ok": True, "video": os.path.basename(video)},
                ensure_ascii=False), "application/json; charset=utf-8")
            return
        if path == "/api/render/cancel":
            with render_lock:
                proc = render_state.get("proc")
                if proc:
                    render_state["cancelled"] = True
                    proc.terminate()
            self.send_body('{"ok": true}', "application/json")
            return
        parts = path.split("/")
        if len(parts) == 4 and parts[1] == "api":
            name, action = parts[2], parts[3]
            review_dir = self.project_dir(name)
            if not review_dir:
                self.send_error(404)
                return
            if action == "decisions":
                length = int(self.headers.get("Content-Length", 0))
                decisions = json.loads(self.rfile.read(length) or b"{}")
                with open(os.path.join(review_dir, "decisions.json"), "w",
                          encoding="utf-8") as fh:
                    json.dump(decisions, fh, ensure_ascii=False, indent=1)
                self.send_body('{"ok": true}', "application/json")
                return
            if action in ("open", "open-folder"):
                with open(os.path.join(review_dir, "review.json"),
                          encoding="utf-8") as fh:
                    review = json.load(fh)
                out = output_path(name, review, review_dir)
                target = out if action == "open" else os.path.dirname(out)
                if action == "open" and not os.path.isfile(out):
                    # fall back to the newest mp4 for this input stem
                    stem = os.path.splitext(
                        os.path.basename(review["input"]))[0]
                    out_dir = os.path.dirname(out)
                    cands = [os.path.join(out_dir, f)
                             for f in os.listdir(out_dir)
                             if f.startswith(stem) and f.endswith(".mp4")]
                    if cands:
                        target = max(cands, key=os.path.getmtime)
                subprocess.Popen(["open", target])
                self.send_body('{"ok": true}', "application/json")
                return
            if action == "render":
                with render_lock:
                    if render_state["running"]:
                        self.send_body('{"ok": false}', "application/json")
                        return
                with open(os.path.join(review_dir, "review.json"),
                          encoding="utf-8") as fh:
                    review = json.load(fh)
                style = parse_qs(urlparse(self.path).query).get(
                    "style", ["blur"])[0]
                if style not in ("blur", "mosaic", "black"):
                    style = "blur"
                threading.Thread(target=run_render,
                                 args=(name, review_dir, review, style),
                                 daemon=True).start()
                self.send_body('{"ok": true}', "application/json")
                return
        self.send_error(404)


def replace_running_server():
    """If an older copy is still serving, stop it (unless a job is
    running) so reopening the app always shows the current version."""
    import time
    import urllib.request
    base = f"http://127.0.0.1:{PORT}"
    try:
        with urllib.request.urlopen(base + "/api/render/status",
                                    timeout=2) as fh:
            if json.load(fh).get("running"):
                return False
    except Exception:
        pass
    try:
        req = urllib.request.Request(base + "/api/quit", method="POST")
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        return False
    for _ in range(30):
        time.sleep(0.2)
        try:
            return ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        except OSError:
            continue
    return None


def main():
    import multiprocessing
    multiprocessing.freeze_support()
    if len(sys.argv) > 2 and sys.argv[1] == "--child":
        script, rest = sys.argv[2], sys.argv[3:]
        if script == "face_review.py":
            import face_review
            return face_review.main(rest)
        if script == "rotate_deface_v2.py":
            import rotate_deface_v2
            return rotate_deface_v2.main(rest)
        return 2
    start_update_check()
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        server = replace_running_server()
        if not server:
            # A job is running in the copy already open; just show it.
            if "--no-browser" not in sys.argv:
                webbrowser.open(url)
            return 0
    print(f"かお消し: {url}", file=sys.stderr)
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
