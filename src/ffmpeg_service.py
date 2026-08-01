import os
import subprocess


def render_video_ffmpeg(video_file, voiceover_wav, final_srt_filepath, output_file, ffmpeg_opts, log_callback=print):
    clean_srt_path = final_srt_filepath.replace("\\", "/")
    escaped_srt = clean_srt_path.replace(":", "\\:")

    sub_color_map = {
        "Vàng (Yellow)": "&H0000FFFF&",
        "Trắng (White)": "&H00FFFFFF&",
        "Xanh Lam (Cyan)": "&H00FFFF00&",
        "Xanh Lá (Green)": "&H0000FF00&",
        "Xanh Dương (Blue)": "&H00FF0000&",
        "Đỏ (Red)": "&H000000FF&",
        "Đen (Black)": "&H00000000&"
    }
    raw_color = ffmpeg_opts.get("sub_color", "Vàng (Yellow)")
    ass_color = sub_color_map.get(raw_color, "&H0000FFFF&")

    fontsize = ffmpeg_opts.get("sub_fontsize", 20)
    sub_font = ffmpeg_opts.get("sub_font", "Arial")

    cmd = ["ffmpeg", "-y", "-max_error_rate", "1.0", "-err_detect", "ignore_err"]
    cmd.extend(["-i", video_file])
    cmd.extend(["-i", voiceover_wav])

    audio_mode = ffmpeg_opts.get("audio_mode", "duck")
    orig_vol = ffmpeg_opts.get("orig_vol", 0.3)
    voice_vol = ffmpeg_opts.get("voice_vol", 1.0)
    sub_mode = ffmpeg_opts.get("sub_mode", "hardsub")

    video_speed = ffmpeg_opts.get("video_speed", 1.0)

    filter_complex = []

    v_curr = "[0:v]"
    if video_speed > 0 and abs(video_speed - 1.0) > 1e-4:
        filter_complex.append(f"{v_curr}setpts=PTS/{video_speed:.4f}[v_speed]")
        v_curr = "[v_speed]"

    bbox_info = ffmpeg_opts.get("bbox_info")
    v_w = bbox_info.get("video_width", 0) if bbox_info else 0
    v_h = bbox_info.get("video_height", 0) if bbox_info else 0

    if v_w == 0 or v_h == 0:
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
                v_w = int(dims[0])
                v_h = int(dims[1])
        except Exception:
            pass

    if v_w <= 0: v_w = 1920
    if v_h <= 0: v_h = 1080

    scaled_fontsize = int(fontsize * (v_h / 288.0))

    if bbox_info and bbox_info.get("detected"):
        y_min = bbox_info.get("y_min", 0)
        y_max = bbox_info.get("y_max", 0)
        box_h = bbox_info.get("box_height", y_max - y_min)

        fit_fontsize = int(box_h * 0.85)
        effective_fontsize = fit_fontsize

        blur_h = max(2, box_h + 2)
        blur_y = max(0, y_min - 1)

        filter_complex.append(f"{v_curr}split[v_main][v_crop]")
        filter_complex.append( f"[v_crop]crop=iw:{blur_h}:0:{blur_y},gblur=sigma=20[v_blur]")
        filter_complex.append(f"[v_main][v_blur]overlay=0:{blur_y}[v_blurred]")
        v_curr = "[v_blurred]"

        if sub_mode == "hardsub":
            y_mid = (y_min + y_max) / 2.0
            margin_v = max(5, int(v_h - y_mid - (effective_fontsize / 2.0)))
            style = f"PlayResX={v_w},PlayResY={v_h},Fontname={sub_font},FontSize={effective_fontsize},PrimaryColour={ass_color},OutlineColour=&H00000000&,BorderStyle=1,Outline=2,Alignment=2,MarginV={margin_v}"
            sub_filter = f"subtitles='{escaped_srt}':original_size={v_w}x{v_h}:force_style='{style}'"
            filter_complex.append(f"{v_curr}{sub_filter}[vout]")
            map_video = ["[vout]"]
        else:
            map_video = [v_curr]
    else:
        if sub_mode == "hardsub":
            style = f"PlayResX={v_w},PlayResY={v_h},Fontname={sub_font},FontSize={scaled_fontsize},PrimaryColour={ass_color},OutlineColour=&H00000000&,BorderStyle=1,Outline=2,Alignment=2"
            sub_filter = f"subtitles='{escaped_srt}':original_size={v_w}x{v_h}:force_style='{style}'"
            filter_complex.append(f"{v_curr}{sub_filter}[vout]")
            map_video = ["[vout]"]
        else:
            if v_curr != "[0:v]":
                map_video = [v_curr]
            else:
                map_video = ["0:v:0"]

    def build_atempo(sp):
        if sp <= 0 or abs(sp - 1.0) < 1e-4:
            return ""
        f_list = []
        curr = sp
        while curr < 0.5:
            f_list.append("atempo=0.5")
            curr /= 0.5
        while curr > 2.0:
            f_list.append("atempo=2.0")
            curr /= 2.0
        f_list.append(f"atempo={curr:.4f}")
        return ",".join(f_list)

    atempo_str = build_atempo(video_speed)

    if audio_mode == "duck":
        a0_filter = f"[0:a]volume={orig_vol:.2f}"
        if atempo_str:
            a0_filter += f",{atempo_str}"
        a0_filter += "[a0]"
        filter_complex.append(
            f"{a0_filter};[1:a]volume={voice_vol:.2f},asplit=2[a1_sc][a1_mix];"
            f"[a0][a1_sc]sidechaincompress=threshold=0.015:ratio=16:attack=20:release=300[aducked];"
            f"[aducked][a1_mix]amix=inputs=2:duration=first:dropout_transition=0:weights=1 1[aout]"
        )
        map_audio = ["[aout]"]
    elif audio_mode == "mix":
        a0_filter = f"[0:a]volume={orig_vol:.2f}"
        if atempo_str:
            a0_filter += f",{atempo_str}"
        a0_filter += "[a0]"
        filter_complex.append(
            f"{a0_filter};[1:a]volume={voice_vol:.2f}[a1];"
            f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=0:weights=1 1[aout]"
        )
        map_audio = ["[aout]"]
    else:  # mute or voice only
        if voice_vol != 1.0:
            filter_complex.append(f"[1:a]volume={voice_vol:.2f}[aout]")
            map_audio = ["[aout]"]
        else:
            map_audio = ["1:a:0"]

    if filter_complex:
        cmd.extend(["-filter_complex", ";".join(filter_complex)])

    cmd.extend(["-map", map_video[0]])
    cmd.extend(["-map", map_audio[0]])

    if sub_mode == "softsub":
        cmd.extend(["-i", clean_srt_path])
        cmd.extend(["-map", "2:s:0", "-c:s", "mov_text"])

    cmd.extend([
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "20",
        "-c:a", "aac",
        "-b:a", "192k",
        output_file
    ])

    log_callback(f"[INFO] FFmpeg render command: {' '.join(cmd)}")
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        err_lines = proc.stderr.strip().splitlines() if proc.stderr else []
        stderr_summary = "\n".join(err_lines[-15:]) if err_lines else "Lỗi không xác định"
        raise RuntimeError(f"FFmpeg Render thất bại:\n{stderr_summary}")

    log_callback(f"[SUCCESS] Đã tạo video thành công: {output_file}")
    return output_file
