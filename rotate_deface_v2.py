#!/usr/bin/env python3
"""Face blurring with CenterFace on the frame and both 90-degree rotations.

The rotation passes catch people lying sideways, whose faces the upright
detector often misses. Detections are tracked across frames so that a brief
detection dropout does not leave a face visible for a few frames.
"""

import argparse
import json
import os
import statistics
import sys


def map_box_from_cw(box, height, width):
    """Map a box from np.rot90(frame, -1) coordinates back to the frame."""
    x1, y1, x2, y2, score = box[:5]
    return [y1, height - x2, y2, height - x1, score] + list(box[5:])


def map_box_from_ccw(box, height, width):
    """Map a box from np.rot90(frame, 1) coordinates back to the frame."""
    x1, y1, x2, y2, score = box[:5]
    return [width - y2, x1, width - y1, x2, score] + list(box[5:])


def iou(a, b):
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    area_a = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    area_b = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def nms(boxes, iou_thresh=0.3):
    kept = []
    for box in sorted(boxes, key=lambda b: b[4], reverse=True):
        if all(iou(box, other) < iou_thresh for other in kept):
            kept.append(box)
    return kept


def center(box):
    return ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)


def match_cost(track_box, box):
    overlap = iou(track_box, box)
    if overlap >= 0.1:
        return 1.0 - overlap
    tx, ty = center(track_box)
    bx, by = center(box)
    diag = max(1.0, ((box[2] - box[0]) ** 2 + (box[3] - box[1]) ** 2) ** 0.5)
    dist = ((tx - bx) ** 2 + (ty - by) ** 2) ** 0.5
    if dist <= 0.75 * diag:
        return 1.0 + dist / diag
    return None


def build_tracks(detections, max_gap=45):
    """Group per-frame detections into tracks.

    detections: list (per frame) of [x1, y1, x2, y2, score] lists.
    Returns a list of dicts mapping frame index to box.
    """
    tracks = []  # each: {"points": {frame: box}, "last_frame": int, "last_box": box}
    for frame_idx, boxes in enumerate(detections):
        candidates = []
        for track_idx, track in enumerate(tracks):
            if frame_idx - track["last_frame"] > max_gap:
                continue
            for box_idx, box in enumerate(boxes):
                cost = match_cost(track["last_box"], box)
                if cost is not None:
                    candidates.append((cost, track_idx, box_idx))
        used_tracks = set()
        used_boxes = set()
        for _cost, track_idx, box_idx in sorted(candidates):
            if track_idx in used_tracks or box_idx in used_boxes:
                continue
            used_tracks.add(track_idx)
            used_boxes.add(box_idx)
            track = tracks[track_idx]
            track["points"][frame_idx] = boxes[box_idx]
            track["last_frame"] = frame_idx
            track["last_box"] = boxes[box_idx]
        for box_idx, box in enumerate(boxes):
            if box_idx not in used_boxes:
                tracks.append(
                    {"points": {frame_idx: box}, "last_frame": frame_idx, "last_box": box}
                )
    return [track["points"] for track in tracks]


def fill_tracks(tracks, n_frames, max_gap=45, extend=15):
    """Interpolate short gaps inside tracks and extend track ends a little.

    Returns a list (per frame) of boxes to blur.
    """
    per_frame = [[] for _ in range(n_frames)]
    for points in tracks:
        frames = sorted(points)
        filled = dict(points)
        for start, end in zip(frames, frames[1:]):
            gap = end - start
            if 1 < gap <= max_gap:
                a, b = points[start], points[end]
                for frame_idx in range(start + 1, end):
                    t = (frame_idx - start) / gap
                    filled[frame_idx] = [a[i] + (b[i] - a[i]) * t for i in range(5)] + list(a[5:])
        first, last = frames[0], frames[-1]
        for frame_idx in range(max(0, first - extend), first):
            filled[frame_idx] = points[first]
        for frame_idx in range(last + 1, min(n_frames, last + extend + 1)):
            filled[frame_idx] = points[last]
        for frame_idx, box in filled.items():
            per_frame[frame_idx].append(box)
    return [nms(boxes) for boxes in per_frame]


def detect_frame(centerface, frame, threshold):
    import numpy as np

    height, width = frame.shape[:2]
    boxes = []
    dets, _ = centerface(frame, threshold=threshold)
    boxes.extend([list(map(float, det)) + ["normal"] for det in dets])
    dets, _ = centerface(np.rot90(frame, -1).copy(), threshold=threshold)
    boxes.extend(map_box_from_cw(list(map(float, det)) + ["cw"], height, width) for det in dets)
    dets, _ = centerface(np.rot90(frame, 1).copy(), threshold=threshold)
    boxes.extend(map_box_from_ccw(list(map(float, det)) + ["ccw"], height, width) for det in dets)
    return nms(boxes)


def filter_detections(detections, thresh, rot_thresh):
    filtered = []
    for boxes in detections:
        kept = []
        for box in boxes:
            limit = thresh if len(box) < 6 or box[5] == "normal" else rot_thresh
            if box[4] >= limit:
                kept.append(box)
        filtered.append(nms(kept))
    return filtered


def track_stats(tracks, fps):
    rows = []
    for idx, points in enumerate(tracks):
        frames = sorted(points)
        boxes = [points[f] for f in frames]
        scores = [b[4] for b in boxes]
        orientations = {}
        for b in boxes:
            key = b[5] if len(b) > 5 else "normal"
            orientations[key] = orientations.get(key, 0) + 1
        cx = statistics.median([(b[0] + b[2]) / 2 for b in boxes])
        cy = statistics.median([(b[1] + b[3]) / 2 for b in boxes])
        w = statistics.median([b[2] - b[0] for b in boxes])
        h = statistics.median([b[3] - b[1] for b in boxes])
        rows.append({
            "track": idx, "dets": len(boxes),
            "first_s": round(frames[0] / fps, 2), "last_s": round(frames[-1] / fps, 2),
            "max_score": round(max(scores), 3), "mean_score": round(sum(scores) / len(scores), 3),
            "center": [round(cx), round(cy)], "size": [round(w), round(h)],
            "orientations": orientations,
        })
    return sorted(rows, key=lambda r: r["dets"], reverse=True)


def filter_tracks(tracks, min_dets, short_track_score):
    kept = []
    for points in tracks:
        max_score = max(b[4] for b in points.values())
        if len(points) >= min_dets or max_score >= short_track_score:
            kept.append(points)
    return kept


def filter_tracks_by_quality(tracks, min_mean, max_score_keep, long_dets, long_mean):
    """Drop tracks that look like furniture: low scores throughout.

    Real faces in the trial had mean scores above 0.75, while the chair
    label and other false tracks stayed below 0.4. A brief but clear face
    (high best score) and a long, moderately scored track are still kept.
    """
    kept = []
    for points in tracks:
        scores = [b[4] for b in points.values()]
        mean_score = sum(scores) / len(scores)
        if mean_score >= min_mean:
            kept.append(points)
        elif max(scores) >= max_score_keep:
            kept.append(points)
        elif len(points) >= long_dets and mean_score >= long_mean:
            kept.append(points)
    return kept


def _box_blur(roi, kx, ky):
    """cv2.blur 相当の箱型ぼかし（numpyのみ）。"""
    import numpy as np
    out = roi.astype(np.float32)
    for axis, k in ((1, kx), (0, ky)):
        if k <= 1:
            continue
        pad = k // 2
        pads = [(0, 0)] * out.ndim
        pads[axis] = (pad, pad)
        padded = np.pad(out, pads, mode="edge")
        csum = np.cumsum(padded, axis=axis, dtype=np.float64)
        zeros_shape = list(csum.shape); zeros_shape[axis] = 1
        csum = np.concatenate([np.zeros(zeros_shape), csum], axis=axis)
        hi = [slice(None)] * out.ndim; lo = [slice(None)] * out.ndim
        hi[axis] = slice(k, k + out.shape[axis]); lo[axis] = slice(0, out.shape[axis])
        out = ((csum[tuple(hi)] - csum[tuple(lo)]) / k).astype(np.float32)
    return np.clip(out, 0, 255).astype(roi.dtype)


def _mosaic(roi, blocks_x, blocks_y):
    import numpy as np
    h, w = roi.shape[:2]
    small_h, small_w = max(1, blocks_y), max(1, blocks_x)
    ys = np.minimum(np.arange(h) * small_h // h, small_h - 1)
    xs = np.minimum(np.arange(w) * small_w // w, small_w - 1)
    small = np.zeros((small_h, small_w) + roi.shape[2:], dtype=np.float64)
    counts = np.zeros((small_h, small_w), dtype=np.float64)
    np.add.at(small, (ys[:, None], xs[None, :]), roi.astype(np.float64))
    np.add.at(counts, (ys[:, None], xs[None, :]), 1.0)
    small /= counts[:, :, None]
    return small[ys[:, None], xs[None, :]].astype(roi.dtype)


def blur_box(frame, box, mask_scale, style="blur"):
    # cv2 は同梱時に読み込みで再帰エラーになる場合があるため使わない
    import numpy as np

    height, width = frame.shape[:2]
    x1, y1, x2, y2 = box[:4]
    grow = mask_scale - 1.0
    w, h = x2 - x1, y2 - y1
    x1 = max(0, int(round(x1 - w * grow)))
    x2 = min(width, int(round(x2 + w * grow)))
    y1 = max(0, int(round(y1 - h * grow)))
    y2 = min(height, int(round(y2 + h * grow)))
    if x2 - x1 < 4 or y2 - y1 < 4:
        return
    roi = frame[y1:y2, x1:x2]
    if style == "black":
        blurred = np.zeros_like(roi)
    elif style == "mosaic":
        blurred = _mosaic(roi, (x2 - x1) // 12, (y2 - y1) // 12)
    else:
        blurred = _box_blur(roi, max(1, (x2 - x1) // 2),
                            max(1, (y2 - y1) // 2))
    yy, xx = np.mgrid[0:y2 - y1, 0:x2 - x1]
    cx, cy = (x2 - x1) / 2, (y2 - y1) / 2
    mask = ((xx - cx) / cx) ** 2 + ((yy - cy) / cy) ** 2 <= 1.0
    roi[mask] = blurred[mask]
    frame[y1:y2, x1:x2] = roi

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input")
    parser.add_argument("-o", "--output")
    parser.add_argument("--detect-only", action="store_true",
                        help="only fill the detection cache, write no video")
    parser.add_argument("--thresh", type=float, default=0.2)
    parser.add_argument("--mask-scale", type=float, default=1.5)
    parser.add_argument("--style", choices=["blur", "mosaic", "black"], default="blur")
    parser.add_argument("--max-gap", type=int, default=45,
                        help="frames of detection dropout to bridge (default 45)")
    parser.add_argument("--extend", type=int, default=15,
                        help="frames to extend each track at both ends (default 15)")
    parser.add_argument("--rot-thresh", type=float, default=None,
                        help="threshold for rotated passes (default: same as --thresh)")
    parser.add_argument("--detect-thresh", type=float, default=0.1,
                        help="low threshold used when filling the detection cache")
    parser.add_argument("--cache", help="JSON file to cache raw detections in")
    parser.add_argument("--min-track-dets", type=int, default=1,
                        help="drop tracks with fewer detections than this")
    parser.add_argument("--short-track-score", type=float, default=1.0,
                        help="keep a short track if its best score reaches this")
    parser.add_argument("--stats-file", help="write per-track statistics as JSON here")
    parser.add_argument("--min-track-mean", type=float, default=0.0,
                        help="drop tracks whose mean score is below this")
    parser.add_argument("--track-max-score-keep", type=float, default=0.75,
                        help="keep a track if its best score reaches this")
    parser.add_argument("--long-track-dets", type=int, default=300,
                        help="detections needed for the long-track exception")
    parser.add_argument("--long-track-mean", type=float, default=0.35,
                        help="mean score needed for the long-track exception")
    args = parser.parse_args(argv)

    import imageio
    from deface.centerface import CenterFace

    try:
        from tqdm import tqdm
    except ImportError:
        def tqdm(iterable, **_kwargs):
            return iterable

    reader = imageio.get_reader(args.input)
    meta = reader.get_meta_data()
    fps = meta["fps"]
    if args.cache and os.path.exists(args.cache):
        with open(args.cache, encoding="utf-8") as fh:
            detections = json.load(fh)
        reader.close()
        print(f"loaded {len(detections)} frames of detections from {args.cache}", file=sys.stderr)
    else:
        centerface = CenterFace()
        detections = []
        for frame in tqdm(reader.iter_data(), desc="detect"):
            detections.append(detect_frame(centerface, frame, args.detect_thresh))
        reader.close()
        if args.cache:
            with open(args.cache, "w", encoding="utf-8") as fh:
                json.dump(detections, fh)

    if args.detect_only:
        print(f"detect-only: {len(detections)} frames cached", file=sys.stderr)
        return 0
    rot_thresh = args.thresh if args.rot_thresh is None else args.rot_thresh
    detections = filter_detections(detections, args.thresh, rot_thresh)
    n_frames = len(detections)
    tracks = build_tracks(detections, max_gap=args.max_gap)
    if args.stats_file:
        with open(args.stats_file, "w", encoding="utf-8") as fh:
            json.dump(track_stats(tracks, fps), fh, ensure_ascii=False, indent=1)
    if args.min_track_mean > 0:
        tracks = filter_tracks_by_quality(
            tracks, args.min_track_mean, args.track_max_score_keep,
            args.long_track_dets, args.long_track_mean)
    tracks = filter_tracks(tracks, args.min_track_dets, args.short_track_score)
    per_frame = fill_tracks(tracks, n_frames, max_gap=args.max_gap, extend=args.extend)
    detected = sum(1 for boxes in detections if boxes)
    print(f"frames={n_frames} fps={fps} tracks={len(tracks)} "
          f"frames_with_detection={detected}", file=sys.stderr)

    writer_kwargs = {"fps": fps, "macro_block_size": 1}
    if meta.get("audio_codec"):
        writer_kwargs["audio_path"] = args.input
        writer_kwargs["audio_codec"] = "copy"
    writer = imageio.get_writer(args.output, format="FFMPEG", mode="I", **writer_kwargs)
    reader = imageio.get_reader(args.input)
    for frame_idx, frame in enumerate(tqdm(reader.iter_data(), total=n_frames, desc="write")):
        frame = frame.copy()
        for box in per_frame[frame_idx]:
            blur_box(frame, box, args.mask_scale, args.style)
        writer.append_data(frame)
    reader.close()
    writer.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
