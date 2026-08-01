import os
import traceback
from vieneu import Vieneu

_VIENEU_ENGINE_CACHE = {}

def get_vieneu_engine():
    if "engine" not in _VIENEU_ENGINE_CACHE:
        print("[INFO] Initializing vieNeuTTS engine...", flush=True)
        _VIENEU_ENGINE_CACHE["engine"] = Vieneu()
    return _VIENEU_ENGINE_CACHE["engine"]


def list_vieneu_voices():
    try:
        engine = get_vieneu_engine()
        if hasattr(engine, "list_preset_voices"):
            return engine.list_preset_voices()
    except Exception as e:
        print(f"[WARNING] Failed to list preset voices: {e}", flush=True)
    return ["Phạm Tuyên"]


def generate_vieneu_tts(
    segments,
    tts_audio_dir,
    voice="Phạm Tuyên",
    tts_batch=10,
    log_callback=print,
    status_callback=lambda s: None,
    progress_callback=lambda p: None
):
    """
    Generates TTS audio files for subtitle segments using vieNeuTTS (Vieneu).
    Saves audio as wf_{index}.wav in tts_audio_dir.
    """
    os.makedirs(tts_audio_dir, exist_ok=True)
    engine = get_vieneu_engine()

    total_segs = len(segments)
    missing_segs = []

    for seg in segments:
        wav_path = os.path.join(tts_audio_dir, f"wf_{seg['index']}.wav").replace("\\", "/")
        mp3_path = os.path.join(tts_audio_dir, f"wf_{seg['index']}.mp3").replace("\\", "/")
        if not ((os.path.exists(wav_path) and os.path.getsize(wav_path) > 0) or
                (os.path.exists(mp3_path) and os.path.getsize(mp3_path) > 0)):
            missing_segs.append(seg)

    if not missing_segs:
        log_callback(f"[RESUME] Đã có đủ {total_segs}/{total_segs} file TTS. Bỏ qua tạo TTS!")
        return

    if len(missing_segs) < total_segs:
        log_callback(f"[RESUME] Tìm thấy {total_segs - len(missing_segs)}/{total_segs} file TTS cũ. Đang tạo {len(missing_segs)} file còn thiếu.")

    num_missing = len(missing_segs)
    processed_count = 0

    for b_idx in range(0, num_missing, tts_batch):
        batch_segs = missing_segs[b_idx : b_idx + tts_batch]
        texts_list = [seg["text"].strip() for seg in batch_segs]

        batch_num = (b_idx // tts_batch) + 1
        total_batches = (num_missing + tts_batch - 1) // tts_batch

        log_callback(f"[INFO] vieNeuTTS Batch {batch_num}/{total_batches}: Tạo audio cho {len(batch_segs)} câu bằng giọng '{voice}'...")
        status_callback(f"Bước 4/5: vieNeuTTS batch {batch_num}/{total_batches}...")

        try:
            audios = engine.infer_batch(texts_list, voice=voice)
            for seg, audio_data in zip(batch_segs, audios):
                out_path = os.path.join(tts_audio_dir, f"wf_{seg['index']}.wav").replace("\\", "/")
                engine.save(audio_data, out_path)
                processed_count += 1

            prog_val = 0.50 + (processed_count / num_missing) * 0.25
            progress_callback(prog_val)
        except Exception as err:
            log_callback(f"[ERROR] vieNeuTTS thất bại ở batch {batch_num}: {err}\n{traceback.format_exc()}")
            raise err

    log_callback(f"[SUCCESS] Hoàn tất tạo {processed_count} file audio TTS.")
