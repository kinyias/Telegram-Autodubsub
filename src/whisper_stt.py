import os
import torch
from faster_whisper import WhisperModel
try:
    from subtitle import us_to_srt_timestamp
except ImportError:
    from .subtitle import us_to_srt_timestamp


_WHISPER_MODEL_CACHE = {}

def get_whisper_model(model_size="large-v3-turbo", device="auto", compute_type="auto"):
    key = (model_size, device, compute_type)
    if key in _WHISPER_MODEL_CACHE:
        return _WHISPER_MODEL_CACHE[key]

    target_device = device
    target_compute = compute_type

    if target_device == "auto":
        target_device = "cuda" if torch.cuda.is_available() else "cpu"

    if target_compute == "auto":
        target_compute = "float16" if target_device == "cuda" else "int8"

    print(f"[Whisper STT] Loading model '{model_size}' on device '{target_device}' ({target_compute})...")
    model = WhisperModel(model_size, device=target_device, compute_type=target_compute)
    _WHISPER_MODEL_CACHE[key] = model
    return model


def transcribe_audio_to_srt(
    audio_path,
    output_srt_path,
    model_size="large-v3-turbo",
    stt_lang="zh",
    device="auto",
    log_callback=print
):
    """
    Transcribes audio_path using faster_whisper model (default: large-v3-turbo)
    and saves the transcribed subtitles to output_srt_path in standard SRT format.
    """
    if not os.path.exists(audio_path):
        raise FileNotFoundError(f"Audio file not found for STT: {audio_path}")

    lang_code = stt_lang.split("-")[0].lower() if stt_lang and stt_lang != "auto" else None

    log_callback(f"[INFO] Bắt đầu nhận diện Speech-to-Text: '{os.path.basename(audio_path)}' (lang='{lang_code or 'auto'}', model='{model_size}')...")

    model = get_whisper_model(model_size=model_size, device=device)
    segments_gen, info = model.transcribe(audio_path, language=lang_code)

    log_callback(f"[INFO] Ngôn ngữ phát hiện: '{info.language}' (độ tin cậy: {info.language_probability:.2f})")

    srt_lines = []
    index = 1
    utterance_count = 0

    for segment in segments_gen:
        text = segment.text.strip()
        if not text:
            continue
        start_us = int(segment.start * 1_000_000)
        end_us = int(segment.end * 1_000_000)

        s_start = us_to_srt_timestamp(start_us)
        s_end = us_to_srt_timestamp(end_us)

        srt_lines.append(f"{index}\n{s_start} --> {s_end}\n{text}\n")
        index += 1
        utterance_count += 1

    srt_content = "\n".join(srt_lines)

    os.makedirs(os.path.dirname(output_srt_path), exist_ok=True)
    with open(output_srt_path, "w", encoding="utf-8") as fp:
        fp.write(srt_content)

    log_callback(f"[SUCCESS] Đã tạo thành công {utterance_count} câu phụ đề: '{output_srt_path}'")
    return output_srt_path
