#!/usr/bin/env python3
"""Review detected face tracks one by one and choose which to blur.

Workflow:
  prepare  build preview images from a detection cache
  serve    open a local web page to toggle blur / no-blur per track
  render   write the blurred video using the saved decisions
"""

import argparse
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rotate_deface_v2 as rd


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


def load_tracks(cache_path, thresh=0.2):
    with open(cache_path, encoding="utf-8") as fh:
        raw = json.load(fh)
    detections = rd.filter_detections(raw, thresh, thresh)
    tracks = rd.build_tracks(detections)
    return detections, tracks


def is_default_blur(points):
    scores = [b[4] for b in points.values()]
    mean_score = sum(scores) / len(scores)
    return (
        mean_score >= 0.5
        or max(scores) >= 0.75
        or (len(points) >= 300 and mean_score >= 0.35)
    )


def representative(points):
    """Frame/box that best shows the face: large and confidently detected."""
    best_frame, best_box, best_value = None, None, -1.0
    for frame_idx, box in points.items():
        area = max(1.0, (box[2] - box[0]) * (box[3] - box[1]))
        value = area * box[4]
        if value > best_value:
            best_frame, best_box, best_value = frame_idx, box, value
    return best_frame, best_box


def extract_frame(video, seconds, out_path, ffmpeg="ffmpeg"):
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-ss", f"{seconds:.3f}", "-i", video,
         "-frames:v", "1", "-q:v", "2", out_path],
        check=True,
    )


def make_previews(frame_path, box, preview_path, crop_path):
    from PIL import Image, ImageDraw

    img = Image.open(frame_path).convert("RGB")
    x1, y1, x2, y2 = [float(v) for v in box[:4]]
    draw = ImageDraw.Draw(img)
    draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=4)
    img.save(preview_path, quality=88)
    w, h = x2 - x1, y2 - y1
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    half = max(w, h) * 1.6
    crop_box = (
        max(0, int(cx - half)), max(0, int(cy - half)),
        min(img.width, int(cx + half)), min(img.height, int(cy + half)),
    )
    crop = Image.open(frame_path).convert("RGB").crop(crop_box)
    crop = crop.resize((320, 320))
    crop.save(crop_path, quality=88)


def cmd_prepare(args):
    detections, tracks = load_tracks(args.cache, args.thresh)
    os.makedirs(args.out_dir, exist_ok=True)
    img_dir = os.path.join(args.out_dir, "img")
    os.makedirs(img_dir, exist_ok=True)
    rows = []
    for idx, points in enumerate(tracks):
        scores = [b[4] for b in points.values()]
        mean_score = sum(scores) / len(scores)
        default_blur = is_default_blur(points)
        if not default_blur and mean_score < args.borderline_mean:
            continue
        frames = sorted(points)
        rep_frame, rep_box = representative(points)
        seconds = rep_frame / args.fps
        frame_path = os.path.join(img_dir, f"track{idx}_frame.jpg")
        preview_path = os.path.join(img_dir, f"track{idx}_preview.jpg")
        crop_path = os.path.join(img_dir, f"track{idx}_crop.jpg")
        extract_frame(args.input, seconds, frame_path,
                      args.ffmpeg or find_tool("ffmpeg") or "ffmpeg")
        make_previews(frame_path, rep_box, preview_path, crop_path)
        os.remove(frame_path)
        rows.append({
            "track": idx,
            "first_s": round(frames[0] / args.fps, 2),
            "last_s": round(frames[-1] / args.fps, 2),
            "rep_s": round(seconds, 2),
            "dets": len(points),
            "mean_score": round(mean_score, 3),
            "max_score": round(max(scores), 3),
            "default_blur": default_blur,
            "preview": f"img/track{idx}_preview.jpg",
            "crop": f"img/track{idx}_crop.jpg",
        })
        print(f"track {idx}: {rows[-1]['first_s']}s-{rows[-1]['last_s']}s "
              f"mean={mean_score:.3f} default_blur={default_blur}", file=sys.stderr)
    review = {
        "input": os.path.abspath(args.input),
        "cache": os.path.abspath(args.cache),
        "fps": args.fps,
        "thresh": args.thresh,
        "tracks": rows,
    }
    with open(os.path.join(args.out_dir, "review.json"), "w", encoding="utf-8") as fh:
        json.dump(review, fh, ensure_ascii=False, indent=1)
    print(f"{len(rows)} tracks to review in {args.out_dir}", file=sys.stderr)
    return 0


HTML = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<title>顔ぼかし確認</title>
<style>
body{font-family:sans-serif;margin:16px;background:#f4f4f4}
header{position:sticky;top:0;background:#fff;padding:10px;border:1px solid #ccc;z-index:2}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:14px;margin-top:14px}
.card{background:#fff;border:3px solid #bbb;padding:8px}
.card.blur{border-color:#c0392b}.card.noblur{border-color:#27ae60}
.card img.preview{width:100%}.card img.crop{width:120px;height:120px;object-fit:cover;float:right}
button{font-size:18px;padding:8px 18px;margin:4px;cursor:pointer}
button.on-blur{background:#c0392b;color:#fff}button.on-noblur{background:#27ae60;color:#fff}
.meta{color:#444;font-size:14px}
</style></head><body>
<header>
<h2 style="margin:4px 0">顔ぼかし確認</h2>
<div id="counts"></div>
<div>
表示:
<button onclick="setFilter('all')">すべて</button>
<button onclick="setFilter('blur')">ぼかす</button>
<button onclick="setFilter('noblur')">ぼかさない</button>
<button onclick="setFilter('borderline')">境界のみ</button>
<button onclick="save()" style="font-weight:bold">決定を保存</button>
<span id="saved"></span>
</div>
<p style="margin:6px 0">赤枠が対象の顔です。ご自身の顔は「ぼかさない」にしてください。境界のみは、自動では外した追跡です。本当の顔なら「ぼかす」にしてください。</p>
</header>
<div class="grid" id="grid"></div>
<script>
let tracks=[], decisions={}, filter='all';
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
    card.innerHTML=`<img class="crop" src="${t.crop}">
      <div class="meta">追跡 ${t.track}<br>${fmt(t.first_s)} - ${fmt(t.last_s)}<br>
      検出 ${t.dets} 回 / 平均 ${t.mean_score} / 最大 ${t.max_score}<br>
      ${t.default_blur?'自動判定: ぼかす':'自動判定: 外した（境界）'}</div>
      <img class="preview" src="${t.preview}">
      <div>
      <button class="${blur?'on-blur':''}" onclick="setDec(${t.track},true)">ぼかす</button>
      <button class="${!blur?'on-noblur':''}" onclick="setDec(${t.track},false)">ぼかさない</button>
      </div>`;
    grid.appendChild(card);
  }
  document.getElementById('counts').textContent=
    `全 ${tracks.length} 件 / ぼかす ${nb} 件 / ぼかさない ${nn} 件`;
}
function setDec(id,blur){decisions[id]=blur;render();}
function setFilter(f){filter=f;render();}
async function save(){
  const res=await fetch('/api/decisions',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify(decisions)});
  document.getElementById('saved').textContent=res.ok?'保存しました':'保存に失敗しました';
}
fetch('/api/tracks').then(r=>r.json()).then(data=>{
  tracks=data.tracks;
  for(const t of tracks)decisions[t.track]=t.default_blur;
  if(data.decisions)for(const k in data.decisions)decisions[k]=data.decisions[k];
  render();
});
</script></body></html>
"""


def cmd_serve(args):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    review_dir = os.path.abspath(args.review_dir)
    with open(os.path.join(review_dir, "review.json"), encoding="utf-8") as fh:
        review = json.load(fh)
    decisions_path = os.path.join(review_dir, "decisions.json")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send_body(self, body, content_type):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                self.send_body(HTML, "text/html; charset=utf-8")
            elif self.path == "/api/tracks":
                data = dict(review)
                if os.path.exists(decisions_path):
                    with open(decisions_path, encoding="utf-8") as fh:
                        data["decisions"] = json.load(fh)
                self.send_body(json.dumps(data, ensure_ascii=False),
                               "application/json; charset=utf-8")
            elif self.path.startswith("/img/"):
                path = os.path.join(review_dir, self.path.lstrip("/"))
                if os.path.isfile(path):
                    with open(path, "rb") as fh:
                        self.send_body(fh.read(), "image/jpeg")
                else:
                    self.send_error(404)
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != "/api/decisions":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", 0))
            decisions = json.loads(self.rfile.read(length) or b"{}")
            with open(decisions_path, "w", encoding="utf-8") as fh:
                json.dump(decisions, fh, ensure_ascii=False, indent=1)
            self.send_body('{"ok": true}', "application/json")

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"http://127.0.0.1:{args.port}/ をブラウザで開いてください。"
          "終わったら Ctrl+C で止めてください。", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def cmd_render(args):
    review_dir = os.path.abspath(args.review_dir)
    with open(os.path.join(review_dir, "review.json"), encoding="utf-8") as fh:
        review = json.load(fh)
    with open(os.path.join(review_dir, "decisions.json"), encoding="utf-8") as fh:
        decisions = {int(k): bool(v) for k, v in json.load(fh).items()}
    detections, tracks = load_tracks(review["cache"], review["thresh"])
    blur_tracks = [tracks[i] for i, blur in sorted(decisions.items()) if blur]
    print(f"blurring {len(blur_tracks)} of {len(decisions)} reviewed tracks",
          file=sys.stderr)
    per_frame = rd.fill_tracks(blur_tracks, len(detections))

    import imageio
    try:
        from tqdm import tqdm
    except ImportError:
        def tqdm(iterable, **_kwargs):
            return iterable

    reader = imageio.get_reader(review["input"])
    meta = reader.get_meta_data()
    writer_kwargs = {"fps": meta["fps"], "macro_block_size": 1}
    if meta.get("audio_codec"):
        writer_kwargs["audio_path"] = review["input"]
        writer_kwargs["audio_codec"] = "copy"
    writer = imageio.get_writer(args.output, format="FFMPEG", mode="I",
                                 **writer_kwargs)
    for frame_idx, frame in enumerate(tqdm(reader.iter_data(),
                                           total=len(detections), desc="write")):
        frame = frame.copy()
        for box in per_frame[frame_idx]:
            rd.blur_box(frame, box, args.mask_scale, args.style)
        writer.append_data(frame)
    reader.close()
    writer.close()
    copy_subtitles(review["input"], args.output)
    return 0


def copy_subtitles(original, output):
    """Copy subtitle streams from the original into the rendered file."""
    ffprobe = find_tool("ffprobe")
    ffmpeg = find_tool("ffmpeg")
    if not ffprobe or not ffmpeg:
        print("subtitle copy skipped: ffmpeg/ffprobe not found",
              file=sys.stderr)
        return
    try:
        probe = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "s",
             "-show_entries", "stream=index", "-of", "csv=p=0", original],
            capture_output=True, text=True, timeout=60)
        if not probe.stdout.strip():
            return
        tmp = output + ".subtmp.mp4"
        mux = subprocess.run(
            [ffmpeg, "-y", "-v", "error", "-i", output, "-i", original,
             "-map", "0", "-map", "1:s", "-c", "copy", tmp],
            capture_output=True, text=True, timeout=600)
        if mux.returncode == 0 and os.path.isfile(tmp):
            os.replace(tmp, output)
            print("subtitle streams copied", file=sys.stderr)
        else:
            print("subtitle copy failed; keeping rendered file",
                  file=sys.stderr)
            if os.path.isfile(tmp):
                os.remove(tmp)
    except Exception as exc:
        print(f"subtitle copy skipped: {exc}", file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("prepare")
    p.add_argument("input")
    p.add_argument("--cache", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--fps", type=float, default=29.97)
    p.add_argument("--thresh", type=float, default=0.2)
    p.add_argument("--borderline-mean", type=float, default=0.4)
    p.add_argument("--ffmpeg", default=None)
    p.set_defaults(func=cmd_prepare)

    p = sub.add_parser("serve")
    p.add_argument("review_dir")
    p.add_argument("--port", type=int, default=8765)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("render")
    p.add_argument("review_dir")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--mask-scale", type=float, default=1.5)
    p.add_argument("--style", choices=["blur", "mosaic", "black"], default="blur")
    p.set_defaults(func=cmd_render)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
