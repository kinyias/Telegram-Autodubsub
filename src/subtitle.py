import math
import re
import os


def ms_to_srt_timestamp(ms):
    ms = max(0, int(ms))
    hours = ms // 3600000
    minutes = (ms % 3600000) // 60000
    seconds = (ms % 60000) // 1000
    millis = ms % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def convert_utterances_to_srt(utterances):
    srt_lines = []
    index = 1
    for item in utterances:
        text = item.get("text", "").strip()
        if not text:
            continue
        start = ms_to_srt_timestamp(item.get("start_time", 0))
        end = ms_to_srt_timestamp(item.get("end_time", 0))
        srt_lines.append(f"{index}\n{start} --> {end}\n{text}\n")
        index += 1
    return "\n".join(srt_lines)


def srt_timestamp_to_us(ts_str):
    ts_str = ts_str.replace(",", ".").strip()
    parts = ts_str.split(":")
    hours = int(parts[0])
    minutes = int(parts[1])
    sec_parts = parts[2].split(".")
    seconds = int(sec_parts[0])
    millis_str = sec_parts[1] if len(sec_parts) > 1 else "0"
    millis_str = (millis_str + "000")[:3]
    millis = int(millis_str)
    total_ms = (hours * 3600 + minutes * 60 + seconds) * 1000 + millis
    return total_ms * 1000


def parse_srt_file(file_path):
    with open(file_path, "r", encoding="utf-8-sig", errors="ignore") as fp:
        content = fp.read()

    blocks = [b.strip() for b in content.replace("\r\n", "\n").replace("\r", "\n").split("\n\n") if b.strip()]
    segments = []

    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        time_idx = -1
        for idx, line in enumerate(lines):
            if "-->" in line:
                time_idx = idx
                break
        if time_idx == -1:
            continue

        time_line = lines[time_idx]
        text_lines = lines[time_idx + 1:]
        text = " ".join(text_lines).strip()
        if not text:
            continue

        parts = time_line.split("-->")
        if len(parts) != 2:
            continue

        start_us = srt_timestamp_to_us(parts[0].strip())
        end_us = srt_timestamp_to_us(parts[1].strip())

        segments.append({
            "index": len(segments) + 1,
            "start_us": start_us,
            "end_us": end_us,
            "text": text
        })

    return segments


def us_to_srt_timestamp(us):
    ms = max(0, int(us // 1000))
    hours = ms // 3600000
    minutes = (ms % 3600000) // 60000
    seconds = (ms % 60000) // 1000
    millis = ms % 1000
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def get_word_weight(word):
    clean_w = re.sub(r'[^\w]', '', word)
    w_len = len(clean_w) if clean_w else len(word)
    weight = max(1, w_len)
    if word.endswith((',', ';', ':', '-')):
        weight += 2
    elif word.endswith(('.', '!', '?')):
        weight += 3
    return weight


def split_words_smart(words, max_words=8):
    n = len(words)
    if n <= max_words:
        return [words]
    k = math.ceil(n / max_words)

    split_indices = [0]
    for m in range(1, k):
        ideal = round(m * (n / k))
        search_start = max(split_indices[-1] + 1, ideal - 4)
        search_end = min(n - (k - m), ideal + 4)

        best_idx = ideal
        best_score = -999
        for j in range(search_start, search_end + 1):
            if j <= split_indices[-1] or j >= n:
                continue
            prev_word = words[j - 1]
            score = 0
            if prev_word.endswith(('.', '!', '?')):
                score += 15
            elif prev_word.endswith((',', ';', ':', '-')):
                score += 8

            dist_penalty = abs(j - ideal) * 1.0
            score -= dist_penalty

            if (j - split_indices[-1]) > max_words or (n - j) > (k - m) * max_words:
                continue
            if score > best_score:
                best_score = score
                best_idx = j
        split_indices.append(best_idx)
    split_indices.append(n)

    chunks = []
    for idx in range(len(split_indices) - 1):
        c = words[split_indices[idx] : split_indices[idx + 1]]
        if c:
            chunks.append(c)
    return chunks


def split_srt_file_max_words(file_path, max_words=8, output_filepath=None):
    segments = parse_srt_file(file_path)
    if not segments:
        return file_path

    new_segments = []
    for seg in segments:
        text = seg["text"].strip()
        words = text.split()
        if not words:
            continue
        if len(words) <= max_words:
            new_segments.append(seg)
        else:
            chunks = split_words_smart(words, max_words=max_words)
            total_duration_us = seg["end_us"] - seg["start_us"]
            weights = [sum(get_word_weight(w) for w in c) for c in chunks]
            total_weight = sum(weights) if sum(weights) > 0 else 1

            curr_start = seg["start_us"]
            cum_weight = 0
            for i, chunk_words in enumerate(chunks):
                chunk_text = " ".join(chunk_words)
                cum_weight += weights[i]
                if i == len(chunks) - 1:
                    curr_end = seg["end_us"]
                else:
                    curr_end = seg["start_us"] + int(total_duration_us * (cum_weight / total_weight))

                if curr_end < curr_start:
                    curr_end = curr_start

                new_segments.append({
                    "start_us": curr_start,
                    "end_us": curr_end,
                    "text": chunk_text
                })
                curr_start = curr_end

    srt_lines = []
    for idx, seg in enumerate(new_segments, start=1):
        s_start = us_to_srt_timestamp(seg["start_us"])
        s_end = us_to_srt_timestamp(seg["end_us"])
        srt_lines.append(f"{idx}\n{s_start} --> {s_end}\n{seg['text']}\n")

    content = "\n".join(srt_lines)
    out_path = output_filepath or file_path
    with open(out_path, "w", encoding="utf-8") as fp:
        fp.write(content)
    return out_path


def sanitize_text_for_tts(text, clean_cjk=False):
    if not text:
        return "."
    clean = re.sub(r'<[^>]+>', '', str(text))
    if clean_cjk:
        clean = re.sub(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+', '', clean)
    clean = re.sub(r'[\x00-\x1f\x7f-\x9f]', '', clean)
    clean = clean.strip()
    if not clean or not re.search(r'[\w\d]', clean, re.UNICODE):
        return "."
    return clean


def is_vivn_voice(voice_info):
    if not isinstance(voice_info, dict):
        return True
    lang = str(voice_info.get("lang", "")).lower()
    lan = str(voice_info.get("lan", "")).lower()
    vtype = str(voice_info.get("voice_type", "")).lower()
    dname = str(voice_info.get("display_name", "")).lower()

    if "vi-vn" in lang or "vi-vn" in vtype or "vi-vn" in dname:
        return True
    if lan == "vi" or "vivn" in vtype or "vi_female" in vtype or "vi_male" in vtype:
        return True
    return False
