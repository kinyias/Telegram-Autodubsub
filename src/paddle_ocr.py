import os
import subprocess

_det_engine_instance = None


def extract_video_frames(video_file, frames_dir, max_frames=30, log_callback=print):
    os.makedirs(frames_dir, exist_ok=True)

    probe_cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        video_file
    ]

    try:
        res = subprocess.run(probe_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        dur = float(res.stdout.strip()) if res.returncode == 0 and res.stdout.strip() else 30.0
    except Exception:
        dur = 30.0

    max_frames = max(1, int(max_frames))
    interval = max(0.5, dur / max_frames)

    cmd = [
        "ffmpeg", "-y",
        "-max_error_rate", "1.0",
        "-err_detect", "ignore_err",
        "-i", video_file,
        "-vf", f"fps=1/{interval:.3f}",
        "-vframes", str(max_frames),
        os.path.join(frames_dir, "frame_%03d.png").replace("\\", "/")
    ]

    log_callback(f"[INFO] Trích xuất tối đa {max_frames} frames: {' '.join(cmd)}")
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def get_det_engine(log_callback=print):
    global _det_engine_instance
    if _det_engine_instance is not None:
        return _det_engine_instance

    try:
        from paddleocr import TextDetection
    except ImportError:
        log_callback("[WARNING] Chưa cài đặt thư viện 'paddleocr'. Bỏ qua tự động blur phụ đề gốc.")
        return None

    try:
        det = TextDetection()
    except Exception as e:
        log_callback(f"[ERROR] Không thể khởi tạo TextDetection: {e}")
        return None

    _det_engine_instance = det
    return det


def detect_subtitle_bbox_paddleocr(frames_dir, video_file,
                                    min_score=0.8, min_box_height=20, padding=0,
                                    log_callback=print):
    det = get_det_engine(log_callback)
    if det is None:
        return None

    v_width, v_height = 0, 0
    try:
        probe_cmd = [
            "ffprobe", "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "csv=s=x:p=0",
            video_file
        ]
        res = subprocess.run(probe_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        if res.returncode == 0 and "x" in res.stdout:
            dims = res.stdout.strip().split("x")
            v_width = int(dims[0])
            v_height = int(dims[1])
    except Exception as e:
        log_callback(f"[FFprobe Info] Không lấy được độ phân giải video: {e}")

    frames = [
        os.path.join(frames_dir, f).replace("\\", "/")
        for f in sorted(os.listdir(frames_dir))
        if f.lower().endswith(".png")
    ]
    if not frames:
        log_callback("[PaddleOCR Warning] Folder frames rỗng, không thể quét OCR.")
        return None

    detected_boxes = []
    log_callback(f"[PaddleOCR] Bắt đầu quét {len(frames)} frames (detection-only) tìm phụ đề ở nửa dưới video...")

    for frame_idx, frame_path in enumerate(frames):
        try:
            output = det.predict(frame_path, batch_size=1)
            if not output:
                continue

            for item in output:
                res_dict = item.get("res", item) if isinstance(item, dict) else item

                polys = res_dict.get("dt_polys", [])
                scores = res_dict.get("dt_scores", [])

                if v_height == 0:
                    try:
                        from PIL import Image
                        with Image.open(frame_path) as img:
                            v_width, v_height = img.size
                    except Exception:
                        v_width, v_height = 1920, 1080

                for i, poly in enumerate(polys):
                    xs = poly[:, 0]
                    ys = poly[:, 1]

                    x_min = int(xs.min())
                    x_max = int(xs.max())
                    y_min = int(ys.min())
                    y_max = int(ys.max())

                    score = scores[i] if i < len(scores) else 1.0

                    if score < min_score:
                        continue
                    if (y_max - y_min) < min_box_height:
                        continue

                    y_center = (y_min + y_max) / 2.0
                    x_center = (x_min + x_max) / 2.0

                    if y_center >= (v_height * 0.45):
                        detected_boxes.append({
                            "frame_idx": frame_idx,
                            "y_min": y_min,
                            "y_max": y_max,
                            "box_height": y_max - y_min,
                            "x_min": x_min,
                            "x_max": x_max,
                            "x_center": x_center,
                            "score": score,
                            "y_center": y_center
                        })
        except Exception as err:
            log_callback(f"[PaddleOCR Error] Quét frame {os.path.basename(frame_path)} thất bại: {err}")

    if not detected_boxes:
        log_callback("[PaddleOCR Info] Không tìm thấy bounding box text phụ đề ở nửa dưới video.")
        return None

    target_boxes = detected_boxes

    clusters = []
    for box in sorted(target_boxes, key=lambda b: b["y_min"]):
        matched_cluster = None
        for c in clusters:
            avg_c_y_min = sum(b["y_min"] for b in c) / len(c)
            if abs(box["y_min"] - avg_c_y_min) <= 6:
                matched_cluster = c
                break
        if matched_cluster is not None:
            matched_cluster.append(box)
        else:
            clusters.append([box])

    total_frames_count = max(1, len(frames))
    cluster_stats = []
    for c in clusters:
        unique_frames = len(set(b["frame_idx"] for b in c))
        avg_y_min = sum(b["y_min"] for b in c) / len(c)
        avg_y_center = sum(b["y_center"] for b in c) / len(c)
        avg_x_center = sum(b["x_center"] for b in c) / len(c)
        avg_box_width = sum(b["x_max"] - b["x_min"] for b in c) / len(c)

        center_offset_ratio = abs(avg_x_center - (v_width / 2.0)) / (v_width / 2.0) if v_width > 0 else 0.0
        frame_ratio = unique_frames / float(total_frames_count)

        is_static_logo = False
        if frame_ratio > 0.85 and (center_offset_ratio > 0.25 or avg_box_width < (v_width * 0.4)):
            is_static_logo = True

        center_penalty = min(1.0, center_offset_ratio)
        cluster_score = unique_frames * (1.0 - 0.5 * center_penalty)

        cluster_stats.append({
            "cluster": c,
            "unique_frames": unique_frames,
            "avg_y_min": avg_y_min,
            "avg_y_center": avg_y_center,
            "avg_x_center": avg_x_center,
            "center_offset_ratio": center_offset_ratio,
            "is_static_logo": is_static_logo,
            "score": cluster_score
        })

    valid_clusters = [cs for cs in cluster_stats if cs["unique_frames"] >= 2 and not cs["is_static_logo"]]

    if not valid_clusters:
        valid_clusters = [cs for cs in cluster_stats if cs["unique_frames"] >= 2]

    selected_boxes = []
    if valid_clusters:
        valid_clusters.sort(key=lambda cs: cs["score"], reverse=True)
        max_frames = valid_clusters[0]["unique_frames"]

        min_required_frames = max(2, int(max_frames * 0.25))
        chosen_clusters = [cs for cs in valid_clusters if cs["unique_frames"] >= min_required_frames]

        for cs in chosen_clusters:
            selected_boxes.extend(cs["cluster"])

        top = valid_clusters[0]
        log_callback(f"[PaddleOCR Priority] Tìm thấy {len(valid_clusters)} cụm y_min hợp lệ. Cụm ưu tiên nhất: y_min ~ {top['avg_y_min']:.0f} ({top['unique_frames']}/{total_frames_count} frames, center offset={top['center_offset_ratio']:.2f}).")
    else:
        log_callback("[PaddleOCR Info] Không có vị trí y_min nào lặp lại >= 2 frames. Sử dụng vị trí tổng hợp tất cả các frame.")
        selected_boxes = target_boxes

    min_y_min = min(b["y_min"] for b in selected_boxes)
    max_y_max = max(b["y_max"] for b in selected_boxes)

    min_y_min = max(0, min_y_min - padding)
    max_y_max = min(v_height, max_y_max + padding) if v_height else max_y_max + padding

    box_height = max_y_max - min_y_min

    bbox_result = {
        "y_min": int(min_y_min),
        "y_max": int(max_y_max),
        "box_height": int(box_height),
        "video_width": v_width,
        "video_height": v_height,
        "detected": True
    }

    log_callback(f"[PaddleOCR SUCCESS] Xử lý thành công bounding box phụ đề: y_min={bbox_result['y_min']}, y_max={bbox_result['y_max']}, height={bbox_result['box_height']} (Video: {v_width}x{v_height})")
    return bbox_result
