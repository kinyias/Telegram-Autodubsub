import os
import sys
import json
import time
import re
import subprocess
import traceback
from copy import deepcopy
import requests

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

try:
    from whisper_stt import transcribe_audio_to_srt
    from vieneu_tts import generate_vieneu_tts
    from capcut_client import (
        BASE,
        compact_json,
        tts_new_body,
        stt_new_body,
        query_body,
        common_query,
        base_headers,
        make_sign_header,
        upload_audio_file,
    )
    from uploader import upload_file as upload_to_storage
    from build_draft_content import probe_duration_seconds
    from config_manager import (
        get_device,
        get_output_dir,
        load_all_configs,
    )
    from subtitle import (
        convert_utterances_to_srt,
        parse_srt_file,
        us_to_srt_timestamp,
        sanitize_text_for_tts,
        split_srt_file_max_words,
        is_vivn_voice,
    )
    from translator import (
        translate_batch_gemini,
        translate_batch_openai,
        parse_ai_translation_response,
    )
    from paddle_ocr import (
        extract_video_frames,
        detect_subtitle_bbox_paddleocr,
    )
    from audio_service import create_combined_voiceover_pcm
    from ffmpeg_service import render_video_ffmpeg
except ImportError:
    from .whisper_stt import transcribe_audio_to_srt
    from .vieneu_tts import generate_vieneu_tts
    from .capcut_client import (
        BASE,
        compact_json,
        tts_new_body,
        stt_new_body,
        query_body,
        common_query,
        base_headers,
        make_sign_header,
        upload_audio_file,
    )
    from .uploader import upload_file as upload_to_storage
    from .build_draft_content import probe_duration_seconds
    from .config_manager import (
        get_device,
        get_output_dir,
        load_all_configs,
    )
    from .subtitle import (
        convert_utterances_to_srt,
        parse_srt_file,
        us_to_srt_timestamp,
        sanitize_text_for_tts,
        split_srt_file_max_words,
        is_vivn_voice,
    )
    from .translator import (
        translate_batch_gemini,
        translate_batch_openai,
        parse_ai_translation_response,
    )
    from .paddle_ocr import (
        extract_video_frames,
        detect_subtitle_bbox_paddleocr,
    )
    from .audio_service import create_combined_voiceover_pcm
    from .ffmpeg_service import render_video_ffmpeg



def get_audio_duration_us(file_path):
    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", file_path
        ]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            dur_sec = float(data.get("format", {}).get("duration", 0))
            if dur_sec > 0:
                return int(dur_sec * 1_000_000)
    except Exception as e:
        print(f"Error getting audio duration with ffprobe: {e}")
    return 3000000


def run_unified_dubsub_worker(
    video_file,
    stt_engine=None,
    tts_engine=None,
    audio_speed=None,
    stt_lang=None,
    do_translate=None,
    trans_config=None,
    voice_info=None,
    tts_speed=None,
    tts_batch=None,
    ffmpeg_opts=None,
    output_file="",
    resume_dir="",
    upload_to_storage_flag=True,
    log_callback=print,
    status_callback=lambda s: None,
    progress_callback=lambda p: None,
    complete_callback=lambda ok, msg, path=None, upload_result=None: None
):
    try:
        device = get_device()
        configs = load_all_configs()

        if stt_engine is None:
            stt_engine = configs.get("stt_engine", "faster_whisper")

        if tts_engine is None:
            tts_engine = configs.get("tts_engine", "capcut")

        speed_cfg = configs.get("speed", {})
        if audio_speed is None:
            audio_speed = speed_cfg.get("audio_speed", 1.0)

        stt_cfg = configs.get("stt", {})
        if stt_lang is None:
            stt_lang = stt_cfg.get("stt_lang", "zh")

        if not trans_config:
            trans_config = deepcopy(configs.get("translator", {}))

        if "is_gemini" not in trans_config:
            trans_config["is_gemini"] = trans_config.get("provider") == "gemini"
        if not trans_config.get("api_key"):
            trans_config["api_key"] = trans_config.get("gemini_api_key") if trans_config["is_gemini"] else trans_config.get("openai_api_key")
        if not trans_config.get("model_name"):
            trans_config["model_name"] = trans_config.get("gemini_model") if trans_config["is_gemini"] else trans_config.get("openai_model")
        if not trans_config.get("base_url"):
            trans_config["base_url"] = trans_config.get("openai_base_url")

        if do_translate is None:
            do_translate = trans_config.get("do_translate", True)

        if not voice_info:
            voice_info = deepcopy(configs.get("voice", {}))

        if tts_speed is None:
            tts_speed = voice_info.get("tts_speed", 1.0)

        if tts_batch is None:
            tts_batch = voice_info.get("tts_batch", 100)

        if not ffmpeg_opts:
            ffmpeg_opts = deepcopy(configs.get("render", {}))

        if "video_speed" not in ffmpeg_opts:
            ffmpeg_opts["video_speed"] = speed_cfg.get("video_speed", audio_speed)

        video_filename = os.path.basename(video_file)
        base_name = os.path.splitext(video_filename)[0]
        ts = time.strftime("%Y%m%d_%H%M%S")
        clean_video_name = re.sub(r'[\\/:*?"<>|]', '_', base_name)

        if resume_dir and os.path.exists(resume_dir):
            wf_output_dir = resume_dir.replace("\\", "/").rstrip("/")
            log_callback(f"[RESUME] Tiếp tục từ folder assets: {wf_output_dir}")
        else:
            wf_folder_name = f"dubsub_wf_{clean_video_name}_{ts}"
            wf_output_dir = os.path.join(get_output_dir(), wf_folder_name).replace("\\", "/")
            os.makedirs(wf_output_dir, exist_ok=True)
            log_callback(f"[INFO] Thư mục lưu assets: {wf_output_dir}")

        if not output_file:
            output_filename = f"dubsub_{clean_video_name}_{ts}.mp4"
            output_file = os.path.join(wf_output_dir, output_filename).replace("\\", "/")

        log_callback(f"[CONFIG] Engine STT: '{stt_engine}', Engine TTS: '{tts_engine}'")

        # --- STEP 1: Extract Audio from Video ---
        target_audio_file = os.path.join(wf_output_dir, f"{clean_video_name}_speed{audio_speed:.2f}.mp3").replace("\\", "/")
        existing_audio_found = False

        if os.path.exists(target_audio_file) and os.path.getsize(target_audio_file) > 0:
            existing_audio_found = True
        else:
            for fname in os.listdir(wf_output_dir):
                if fname.lower().endswith(".mp3") and os.path.isfile(os.path.join(wf_output_dir, fname)):
                    fpath = os.path.join(wf_output_dir, fname).replace("\\", "/")
                    if os.path.getsize(fpath) > 0 and not fname.startswith("wf_"):
                        target_audio_file = fpath
                        existing_audio_found = True
                        break

        if existing_audio_found:
            log_callback(f"[STEP 1/5 RESUME] Đã có audio cũ: '{target_audio_file}'")
            status_callback("Bước 1/5: Đã có audio cũ...")
            progress_callback(0.10)
        else:
            log_callback(f"[STEP 1/5] Tách audio từ video '{video_filename}' (speed={audio_speed:.2f}x)...")
            status_callback(f"Bước 1/5: Tách audio ({audio_speed:.2f}x)...")
            progress_callback(0.05)

            cmd = [
                "ffmpeg", "-y",
                "-max_error_rate", "1.0",
                "-err_detect", "ignore_err",
                "-i", video_file,
                "-vn",
                "-filter:a", f"atempo={audio_speed:.2f}",
                "-acodec", "libmp3lame",
                "-q:a", "2",
                target_audio_file
            ]
            log_callback(f"[FFmpeg Cmd] {' '.join(cmd)}")
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            if proc.returncode != 0:
                err_lines = proc.stderr.strip().splitlines() if proc.stderr else []
                stderr_summary = "\n".join(err_lines[-15:]) if err_lines else "Lỗi không xác định"
                raise RuntimeError(f"Tách audio bằng FFmpeg thất bại:\n{stderr_summary}")

            log_callback(f"[SUCCESS] Đã tách audio: {target_audio_file}")
            progress_callback(0.10)

        # --- STEP 2: Speech-to-Text (STT) ---
        existing_stt_srt = None
        for fname in os.listdir(wf_output_dir):
            if fname.lower().endswith(".srt") and "_stt_" in fname.lower() and "rendered_" not in fname.lower():
                fpath = os.path.join(wf_output_dir, fname).replace("\\", "/")
                if os.path.getsize(fpath) > 0:
                    existing_stt_srt = fpath
                    break

        if not existing_stt_srt:
            for fname in os.listdir(wf_output_dir):
                if fname.lower().endswith(".srt") and "translated" not in fname.lower() and "rendered_" not in fname.lower():
                    fpath = os.path.join(wf_output_dir, fname).replace("\\", "/")
                    if os.path.getsize(fpath) > 0:
                        existing_stt_srt = fpath
                        break

        if existing_stt_srt:
            raw_srt_filepath = existing_stt_srt
            log_callback(f"[STEP 2/5 RESUME] Đã tìm thấy STT SRT cũ: '{raw_srt_filepath}'")
            status_callback("Bước 2/5: Đã có SRT...")
            progress_callback(0.30)
        else:
            raw_srt_filename = f"{clean_video_name}_stt_{ts}.srt"
            raw_srt_filepath = os.path.join(wf_output_dir, raw_srt_filename).replace("\\", "/")

            if stt_engine == "faster_whisper":
                log_callback(f"[STEP 2/5] STT bằng faster_whisper (model='large-v3-turbo', lang='{stt_lang}')...")
                status_callback("Bước 2/5: Chạy STT (Faster Whisper)...")
                progress_callback(0.15)

                transcribe_audio_to_srt(
                    audio_path=target_audio_file,
                    output_srt_path=raw_srt_filepath,
                    model_size="large-v3-turbo",
                    stt_lang=stt_lang,
                    log_callback=log_callback
                )
            else:  # CapCut STT
                log_callback(f"[STEP 2/5] STT bằng CapCut API (lang='{stt_lang}')...")
                status_callback("Bước 2/5: Upload & chạy STT CapCut...")
                progress_callback(0.15)

                upload_info = upload_audio_file(target_audio_file, device)
                audio_vid = upload_info["vid"]
                audio_md5 = upload_info["md5"]
                duration_ms = upload_info.get("duration_ms", 10000)

                log_callback(f"[CapCut STT Upload] VID: {audio_vid}, Duration: {duration_ms}ms")
                progress_callback(0.20)

                babi, body = stt_new_body(audio_vid, audio_md5, duration_ms, stt_lang, "vi-VN", False)
                body_text = compact_json(body)

                path = "/lv/v1/common_task/new"
                query = common_query(device, babi, include_region=True)
                url = BASE + path + "?" + requests.compat.urlencode(query)
                headers = base_headers(device, body_text, appid=False)
                if "sign" not in {k.lower(): v for k, v in headers.items()}:
                    headers["sign"] = make_sign_header(url, device["appvr"], headers["device-time"], device["tdid"], device.get("pf", "4"))

                resp = requests.post(url, headers=headers, data=body_text.encode("utf-8"), timeout=30)
                data = resp.json()
                if data.get("ret") != "0" or not data.get("data", {}).get("tasks"):
                    raise RuntimeError(f"Tạo task STT CapCut thất bại: {resp.text}")

                task_item = data["data"]["tasks"][0]
                task_id = task_item["id"]
                token = task_item["token"]
                log_callback(f"[CapCut STT Task Created] Task ID: {task_id}")

                utterances = None
                for i in range(40):
                    time.sleep(2.0)
                    q_body = query_body(task_id, token, "cc_audio_subtitle_asr")
                    q_body_text = compact_json(q_body)
                    q_path = "/lv/v1/common_task/query"
                    q_query = common_query(device, None, include_region=False)
                    q_url = BASE + q_path + "?" + requests.compat.urlencode(q_query)
                    q_headers = base_headers(device, q_body_text, appid=False)
                    if "sign" not in {k.lower(): v for k, v in q_headers.items()}:
                        q_headers["sign"] = make_sign_header(q_url, device["appvr"], q_headers["device-time"], device["tdid"], device.get("pf", "4"))

                    q_resp = requests.post(q_url, headers=q_headers, data=q_body_text.encode("utf-8"), timeout=30)
                    q_data = q_resp.json()

                    if q_data.get("ret") == "0" and q_data.get("data", {}).get("tasks"):
                        curr_task = q_data["data"]["tasks"][0]
                        status = curr_task.get("status")
                        progress_val = curr_task.get("progress", 0)

                        if status == "processing":
                            status_callback(f"Bước 2/5: Đang nhận diện CapCut STT... ({progress_val}%)")
                            progress_callback(0.20 + (progress_val / 100.0) * 0.10)
                        elif status == "succeed":
                            payload_str = curr_task.get("payload", "{}")
                            payload_json = json.loads(payload_str)
                            utterances = payload_json.get("utterances", [])
                            break
                        elif status == "failed":
                            raise RuntimeError(f"CapCut STT Task thất bại: {curr_task.get('failed_node_key')}")

                if utterances is None:
                    raise RuntimeError("Không lấy được kết quả CapCut STT.")

                raw_srt_content = convert_utterances_to_srt(utterances)
                with open(raw_srt_filepath, "w", encoding="utf-8") as fp:
                    fp.write(raw_srt_content)

            log_callback(f"[SUCCESS] Đã tạo file STT SRT: {raw_srt_filepath}")
            progress_callback(0.30)

        # --- STEP 3: Subtitle Translation (Optional) ---
        final_srt_filepath = raw_srt_filepath
        if do_translate:
            existing_trans_srt = None
            for fname in os.listdir(wf_output_dir):
                if fname.lower().endswith(".srt") and "translated" in fname.lower() and "rendered_" not in fname.lower():
                    fpath = os.path.join(wf_output_dir, fname).replace("\\", "/")
                    if os.path.getsize(fpath) > 0:
                        existing_trans_srt = fpath
                        break

            if existing_trans_srt:
                final_srt_filepath = existing_trans_srt
                log_callback(f"[STEP 3/5 RESUME] Đã tìm thấy SRT dịch cũ: '{final_srt_filepath}'")
                status_callback("Bước 3/5: Đã có SRT dịch cũ...")
                progress_callback(0.50)
            else:
                provider_name = "Gemini" if trans_config.get("is_gemini") else "OpenAI"
                log_callback(f"[STEP 3/5] Dịch phụ đề bằng AI ({provider_name})...")
                status_callback("Bước 3/5: Dịch phụ đề AI...")

                segments = parse_srt_file(raw_srt_filepath)
                if not segments:
                    raise RuntimeError("File phụ đề từ STT rỗng!")

                total_segs = len(segments)
                b_size = trans_config.get("batch_size", 50)
                total_b = (total_segs + b_size - 1) // b_size
                translated_map = {}

                for b_idx in range(0, total_segs, b_size):
                    batch_segs = segments[b_idx : b_idx + b_size]
                    batch_num = (b_idx // b_size) + 1

                    status_callback(f"Bước 3/5: Dịch batch {batch_num}/{total_b} ({len(batch_segs)} câu)...")

                    lines_to_translate = [f"{seg['index']}: {seg['text']}" for seg in batch_segs]
                    lines_block = "\n".join(lines_to_translate)
                    full_prompt = (
                        f"Yêu cầu:\n"
                        f"1. Dịch các câu phụ đề sau đây.\n"
                        f"2. BẮT BUỘC GIỮ NGUYÊN số thứ tự index ở đầu mỗi câu (Ví dụ: '1: Câu đã dịch').\n"
                        f"3. Không thêm bớt số câu, không gộp dòng hay giải thích thêm.\n\n"
                        f"Phong cách dịch:\n{trans_config.get('prompt_style', '')}\n\n"
                        f"Danh sách câu cần dịch:\n{lines_block}"
                    )

                    if trans_config.get("is_gemini"):
                        raw_resp = translate_batch_gemini(trans_config.get("api_key"), trans_config.get("model_name"), full_prompt)
                    else:
                        raw_resp = translate_batch_openai(trans_config.get("base_url"), trans_config.get("api_key"), trans_config.get("model_name"), full_prompt)

                    batch_trans = parse_ai_translation_response(raw_resp, batch_segs)
                    translated_map.update(batch_trans)

                    prog_val = 0.30 + ((b_idx + len(batch_segs)) / total_segs) * 0.20
                    progress_callback(prog_val)

                srt_lines = []
                for seg in segments:
                    idx = seg["index"]
                    s_start = us_to_srt_timestamp(seg["start_us"])
                    s_end = us_to_srt_timestamp(seg["end_us"])
                    t_text = translated_map.get(idx, seg["text"])
                    srt_lines.append(f"{idx}\n{s_start} --> {s_end}\n{t_text}\n")

                translated_srt_content = "\n".join(srt_lines)
                trans_srt_filename = f"{clean_video_name}_translated_{ts}.srt"
                final_srt_filepath = os.path.join(wf_output_dir, trans_srt_filename).replace("\\", "/")
                with open(final_srt_filepath, "w", encoding="utf-8") as fp:
                    fp.write(translated_srt_content)

                log_callback(f"[SUCCESS] Đã lưu file SRT dịch: {final_srt_filepath}")
        else:
            log_callback("[STEP 3/5] Bỏ qua dịch phụ đề.")

        progress_callback(0.50)

        # --- STEP 4: Generate Voice-over TTS Audio ---
        log_callback(f"[STEP 4/5] Tạo giọng nói TTS ({tts_engine}) từ SRT '{os.path.basename(final_srt_filepath)}'...")
        status_callback("Bước 4/5: Tạo audio TTS...")

        segments = parse_srt_file(final_srt_filepath)
        if not segments:
            raise RuntimeError("Không có câu phụ đề nào để tạo TTS!")

        tts_audio_dir = os.path.join(wf_output_dir, "tts_audio").replace("\\", "/")
        os.makedirs(tts_audio_dir, exist_ok=True)

        if tts_engine == "vieneu":
            voice_name = voice_info.get("voice", "Phạm Tuyên")
            generate_vieneu_tts(
                segments=segments,
                tts_audio_dir=tts_audio_dir,
                voice=voice_name,
                tts_batch=tts_batch,
                log_callback=log_callback,
                status_callback=status_callback,
                progress_callback=progress_callback
            )
        else:  # CapCut TTS
            voice_type = voice_info.get("voice_type", "BV074_streaming")
            resource_id = voice_info.get("resource_id", "7102355709945188865")
            total_segs = len(segments)

            missing_segs = []
            for seg in segments:
                audio_filename = f"wf_{seg['index']}.mp3"
                audio_filepath = os.path.join(tts_audio_dir, audio_filename).replace("\\", "/")
                if not (os.path.exists(audio_filepath) and os.path.getsize(audio_filepath) > 0):
                    missing_segs.append(seg)

            if not missing_segs:
                log_callback(f"[RESUME] Đã có đủ {total_segs}/{total_segs} file TTS cũ. Bỏ qua!")
                status_callback("Bước 4/5: Đã có audio TTS...")
                progress_callback(0.75)
            else:
                all_subtitle_results = []
                num_missing = len(missing_segs)
                clean_cjk_flag = is_vivn_voice(voice_info)
                for b_idx in range(0, num_missing, tts_batch):
                    batch_segs = missing_segs[b_idx : b_idx + tts_batch]
                    texts_list = [sanitize_text_for_tts(seg["text"], clean_cjk=clean_cjk_flag) for seg in batch_segs]
                    batch_num = (b_idx // tts_batch) + 1
                    total_batches = (num_missing + tts_batch - 1) // tts_batch

                    log_callback(f"[TTS Batch {batch_num}/{total_batches}] Gửi request CapCut TTS ({len(batch_segs)} câu)...")
                    status_callback(f"Bước 4/5: Đang tạo TTS batch {batch_num}/{total_batches}...")

                    babi, body = tts_new_body(texts_list, voice_type, resource_id, tts_speed, device)
                    body_text = compact_json(body)

                    path = "/lv/v1/common_task/new"
                    query = common_query(device, babi, include_region=True)
                    url = BASE + path + "?" + requests.compat.urlencode(query)
                    headers = base_headers(device, body_text, appid=True)
                    if "sign" not in {k.lower(): v for k, v in headers.items()}:
                        headers["sign"] = make_sign_header(url, device["appvr"], headers["device-time"], device["tdid"], device.get("pf", "4"))

                    resp = requests.post(url, headers=headers, data=body_text.encode("utf-8"), timeout=30)
                    data = resp.json()
                    if data.get("ret") != "0" or not data.get("data", {}).get("tasks"):
                        raise RuntimeError(f"Tạo TTS task batch {batch_num} thất bại: {resp.text}")

                    task_item = data["data"]["tasks"][0]
                    task_id = task_item["id"]
                    token = task_item["token"]

                    subtitles = []
                    for poll_i in range(30):
                        time.sleep(1.0)
                        q_body = query_body(task_id, token, "sami_text_to_speech")
                        q_body_text = compact_json(q_body)
                        q_path = "/lv/v1/common_task/query"
                        q_query = common_query(device, None, include_region=False)
                        q_url = BASE + q_path + "?" + requests.compat.urlencode(q_query)
                        q_headers = base_headers(device, q_body_text, appid=True)
                        if "sign" not in {k.lower(): v for k, v in q_headers.items()}:
                            q_headers["sign"] = make_sign_header(q_url, device["appvr"], q_headers["device-time"], device["tdid"], device.get("pf", "4"))

                        q_resp = requests.post(q_url, headers=q_headers, data=q_body_text.encode("utf-8"), timeout=30)
                        q_data = q_resp.json()

                        if q_data.get("ret") == "0" and q_data.get("data", {}).get("tasks"):
                            curr_task = q_data["data"]["tasks"][0]
                            status = curr_task.get("status")
                            if status == "succeed":
                                payload_str = curr_task.get("payload", "{}")
                                payload_json = json.loads(payload_str)
                                subtitles = payload_json.get("audio_subtitles", [])
                                if subtitles:
                                    break
                            elif status == "failed":
                                raise RuntimeError(f"Task TTS batch {batch_num} thất bại trên server.")

                    if not subtitles:
                        raise RuntimeError(f"Không lấy được kết quả TTS cho batch {batch_num}.")

                    for seg, sub in zip(batch_segs, subtitles):
                        all_subtitle_results.append((seg, sub))

                    prog_val = 0.50 + (len(all_subtitle_results) / num_missing) * 0.15
                    progress_callback(prog_val)

                total_files = len(all_subtitle_results)
                log_callback(f"Đang tải {total_files} file audio TTS...")
                status_callback(f"Tải {total_files} file audio...")

                for idx, (seg, sub) in enumerate(all_subtitle_results):
                    speech_url = sub.get("speech_url")
                    if not speech_url:
                        continue

                    audio_resp = requests.get(speech_url, timeout=60)
                    audio_filename = f"wf_{seg['index']}.mp3"
                    audio_filepath = os.path.join(tts_audio_dir, audio_filename).replace("\\", "/")
                    with open(audio_filepath, "wb") as fp:
                        fp.write(audio_resp.content)

                    prog_val = 0.65 + ((idx + 1) / total_files) * 0.10
                    progress_callback(prog_val)

        audio_items = []
        max_end_us = 0
        for seg in segments:
            audio_filepath = os.path.join(tts_audio_dir, f"wf_{seg['index']}.wav").replace("\\", "/")
            if not (os.path.exists(audio_filepath) and os.path.getsize(audio_filepath) > 0):
                audio_filepath = os.path.join(tts_audio_dir, f"wf_{seg['index']}.mp3").replace("\\", "/")

            if os.path.exists(audio_filepath) and os.path.getsize(audio_filepath) > 0:
                dur_us = get_audio_duration_us(audio_filepath)
                st_us = seg["start_us"]
                audio_items.append({
                    "path": audio_filepath,
                    "duration_us": dur_us,
                    "start_us": st_us,
                    "text": seg["text"]
                })
                if st_us + dur_us > max_end_us:
                    max_end_us = st_us + dur_us

        v_speed = ffmpeg_opts.get("video_speed", audio_speed)
        video_dur_s = probe_duration_seconds(video_file)
        if v_speed > 0 and abs(v_speed - 1.0) > 1e-4:
            scaled_video_dur = video_dur_s / v_speed
        else:
            scaled_video_dur = video_dur_s

        if scaled_video_dur <= 0:
            scaled_video_dur = max_end_us / 1_000_000.0 if max_end_us > 0 else 60.0

        # --- STEP 5: Synthesize Voice-over & FFmpeg Render Video ---
        log_callback("[STEP 5/5] Đang ghép timeline voiceover...")
        status_callback("Bước 5/5: Tổng hợp Voiceover PCM WAV...")
        progress_callback(0.80)

        voiceover_wav = os.path.join(wf_output_dir, "combined_voiceover.wav").replace("\\", "/")
        create_combined_voiceover_pcm(audio_items, scaled_video_dur, voiceover_wav, tts_speed=tts_speed)

        log_callback(f"[STEP 5/5] Đang render video đầu ra bằng FFmpeg: {output_file}")
        status_callback("Bước 5/5: Đang render video bằng FFmpeg...")
        progress_callback(0.85)

        has_orig_audio = False
        try:
            p_cmd = ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", video_file]
            p_res = subprocess.run(p_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
            if "audio" in p_res.stdout.lower():
                has_orig_audio = True
        except Exception:
            has_orig_audio = True

        do_blur_orig = ffmpeg_opts.get("do_blur_orig", True)
        bbox_info = None

        if do_blur_orig:
            bbox_file = os.path.join(wf_output_dir, "subtitle_bbox.json").replace("\\", "/")

            if os.path.exists(bbox_file) and os.path.getsize(bbox_file) > 0:
                try:
                    with open(bbox_file, "r", encoding="utf-8") as fp:
                        bbox_info = json.load(fp)
                    log_callback(f"[RESUME] Đã load bbox phụ đề cũ: y_min={bbox_info.get('y_min')}, y_max={bbox_info.get('y_max')}")
                except Exception as e:
                    log_callback(f"[WARNING] Lỗi đọc subtitle_bbox.json: {e}")

            if not bbox_info:
                frames_dir = os.path.join(wf_output_dir, "frames").replace("\\", "/")
                max_frames = int(ffmpeg_opts.get("max_frames_detect_subs", 30))
                log_callback(f"[PRE-RENDER] Trích xuất {max_frames} frames từ video...")
                status_callback(f"Pre-Render: Trích xuất {max_frames} frames...")

                extract_video_frames(video_file, frames_dir, max_frames=max_frames, log_callback=log_callback)

                log_callback("[PRE-RENDER] Đang dùng PaddleOCR quét vị trí phụ đề gốc...")
                status_callback("Pre-Render: Quét vị trí phụ đề PaddleOCR...")

                bbox_info = detect_subtitle_bbox_paddleocr(frames_dir, video_file, log_callback=log_callback)
                if bbox_info:
                    try:
                        with open(bbox_file, "w", encoding="utf-8") as fp:
                            json.dump(bbox_info, fp, indent=2)
                    except Exception as e:
                        log_callback(f"[WARNING] Lỗi ghi subtitle_bbox.json: {e}")
        else:
            log_callback("[INFO] Tùy chọn 'Blur phụ đề gốc' tắt -> Bỏ qua PaddleOCR.")

        render_opts = deepcopy(ffmpeg_opts)
        render_opts["video_speed"] = v_speed
        if bbox_info:
            render_opts["bbox_info"] = bbox_info

        if render_opts.get("audio_mode") == "mix" and not has_orig_audio:
            log_callback("[INFO] Video gốc không có audio, chuyển về chế độ voice only.")
            render_opts["audio_mode"] = "mute"

        sub_max_words = render_opts.get("sub_max_words", 8)
        render_srt_filepath = final_srt_filepath
        if sub_max_words > 0 and os.path.exists(final_srt_filepath):
            opt_srt_name = f"rendered_max{sub_max_words}_{os.path.basename(final_srt_filepath)}"
            opt_srt_path = os.path.join(wf_output_dir, opt_srt_name).replace("\\", "/")
            render_srt_filepath = split_srt_file_max_words(final_srt_filepath, max_words=sub_max_words, output_filepath=opt_srt_path)

        render_video_ffmpeg(video_file, voiceover_wav, render_srt_filepath, output_file, render_opts, log_callback=log_callback)

        log_callback(f"[SUCCESS] Đã render hoàn tất: {output_file}")
        progress_callback(0.95)

        # --- STEP 6: Final Storage Upload Phase ---
        upload_res = None
        if upload_to_storage_flag:
            log_callback("[FINAL STEP] Đang upload video lên storage.to...")
            status_callback("Đang upload video lên storage.to...")
            try:
                upload_res = upload_to_storage(output_file, log_callback=log_callback)
                log_callback(f"[STORAGE UPLOAD COMPLETE] URL chia sẻ: {upload_res.get('url')}")
            except Exception as up_err:
                log_callback(f"[STORAGE UPLOAD ERROR] Upload thất bại: {up_err}")

        progress_callback(1.0)
        success_msg = f"Hoàn tất xử lý video!\nVideo: {output_file}"
        if upload_res and upload_res.get("url"):
            success_msg += f"\nLink storage.to: {upload_res['url']}"

        complete_callback(True, success_msg, output_file, upload_res)
        return output_file, upload_res

    except Exception as err:
        err_msg = str(err)
        log_callback(f"[WORKFLOW ERROR] {err_msg}\n{traceback.format_exc()}")
        progress_callback(0.0)
        complete_callback(False, f"Lỗi DubSub Workflow: {err_msg}", None, None)
        raise err
