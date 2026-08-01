import os
import struct
import subprocess
import wave
try:
    from build_draft_content import probe_duration_seconds
except ImportError:
    from .build_draft_content import probe_duration_seconds



def _build_atempo_filter(speed_factor: float) -> str:
    """
    ffmpeg atempo chỉ hỗ trợ 0.5 - 2.0 mỗi filter.
    Hàm này chain nhiều atempo lại nếu speed_factor vượt khoảng đó.
    """
    if speed_factor <= 0:
        return "atempo=1.0"

    filters = []
    remaining = speed_factor
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.4f}")
    return ",".join(filters)


def create_combined_voiceover_pcm(audio_items, total_duration_s, output_wav_path,
                                   sample_rate=44100, channels=2, tts_speed=1.0):
    bytes_per_sample = 2
    frame_size = bytes_per_sample * channels
    total_frames = int((total_duration_s + 3.0) * sample_rate)
    buffer_size = total_frames * frame_size
    master_pcm = bytearray(buffer_size)

    sorted_items = sorted(audio_items, key=lambda x: x.get("start_us", 0))
    last_end_s = 0.0

    for idx, item in enumerate(sorted_items):
        audio_path = item["path"]
        orig_start_s = item["start_us"] / 1_000_000.0

        if not os.path.exists(audio_path) or os.path.getsize(audio_path) == 0:
            continue

        actual_start_s = max(orig_start_s, last_end_s + (0.05 if last_end_s > 0 else 0.0))

        dur_us = item.get("duration_us", 0)
        dur_s = dur_us / 1_000_000.0 if dur_us > 0 else probe_duration_seconds(audio_path)

        extra_factor = 1.0
        if idx + 1 < len(sorted_items):
            next_orig_start_s = sorted_items[idx + 1]["start_us"] / 1_000_000.0
            avail_window_s = next_orig_start_s - actual_start_s
            if avail_window_s > 0.1 and dur_s > avail_window_s:
                req_factor = dur_s / avail_window_s
                extra_factor = min(1.5, max(1.0, req_factor))

        speed_factor = tts_speed * extra_factor

        if abs(speed_factor - 1.0) > 0.02:
            atempo_chain = _build_atempo_filter(speed_factor)
            cmd = [
                "ffmpeg", "-y",
                "-i", audio_path,
                "-filter:a", atempo_chain,
                "-f", "s16le", "-acodec", "pcm_s16le",
                "-ar", str(sample_rate), "-ac", str(channels),
                "pipe:1"
            ]
        else:
            cmd = [
                "ffmpeg", "-y",
                "-i", audio_path,
                "-f", "s16le", "-acodec", "pcm_s16le",
                "-ar", str(sample_rate), "-ac", str(channels),
                "pipe:1"
            ]

        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        pcm_data = proc.stdout
        if not pcm_data:
            continue

        num_samples = len(pcm_data) // 2
        item_samples = struct.unpack(f"<{num_samples}h", pcm_data)

        actual_duration_s = (len(item_samples) / channels) / sample_rate
        last_end_s = actual_start_s + actual_duration_s

        start_frame = int(actual_start_s * sample_rate)
        master_sample_start = start_frame * channels
        master_samples_count = len(master_pcm) // 2

        required_samples = master_sample_start + len(item_samples)
        if required_samples > master_samples_count:
            additional_bytes = (required_samples - master_samples_count) * 2
            master_pcm.extend(b'\x00' * additional_bytes)
            master_samples_count = len(master_pcm) // 2

        actual_count = min(len(item_samples), master_samples_count - master_sample_start)
        if actual_count <= 0:
            continue

        master_pcm[master_sample_start * 2 : (master_sample_start + actual_count) * 2] = pcm_data[:actual_count * 2]

    final_duration_s = max(total_duration_s, last_end_s)
    final_frames = int(final_duration_s * sample_rate)
    final_bytes = final_frames * frame_size
    master_pcm = master_pcm[:final_bytes]

    os.makedirs(os.path.dirname(output_wav_path), exist_ok=True)
    with wave.open(output_wav_path, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(bytes_per_sample)
        wf.setframerate(sample_rate)
        wf.writeframes(master_pcm)

    return output_wav_path
