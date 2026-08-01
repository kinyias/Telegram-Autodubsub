import os
import re
import sys
import time
import requests

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

BASE_URL = "https://gendownload.com"
EXTRACT_API = f"{BASE_URL}/api/extract"
CHANNEL_API = f"{BASE_URL}/api/channel"
ZIP_API = f"{BASE_URL}/api/zip"
HEALTH_API = f"{BASE_URL}/api/health"


def extract_url_from_text(text: str) -> str | None:
    """Trích xuất URL đầu tiên dạng http/https từ văn bản."""
    if not text or not isinstance(text, str):
        return None
    match = re.search(r"https?://[^\s，,;\)\]]+", text.strip())
    if match:
        return match.group(0)
    return None


def is_video_share_url(text: str) -> bool:
    """Kiểm tra văn bản có chứa URL video hợp lệ hay không."""
    return extract_url_from_text(text) is not None


def extract_video_info(video_url: str, timeout: int = 30) -> dict | None:
    """
    POST /api/extract
    Lấy danh sách các lựa chọn download và thông tin video (title, thumbnail, duration, formats...).
    """
    try:
        resp = requests.post(
            EXTRACT_API,
            json={"url": video_url},
            headers={"Content-Type": "application/json"},
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"[EXTRACT ERROR] Lỗi khi gọi API {EXTRACT_API}: {e}")
        return None


def fetch_channel_videos(channel_url: str, limit: int = 30, timeout: int = 30) -> dict | None:
    """
    POST /api/channel
    Lấy danh sách video trong kênh, playlist hoặc profile người dùng.
    """
    try:
        resp = requests.post(
            CHANNEL_API,
            json={"url": channel_url, "limit": limit},
            headers={"Content-Type": "application/json"},
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"[CHANNEL ERROR] Lỗi khi gọi API {CHANNEL_API}: {e}")
        return None


def create_zip_download_link(urls: list[str], quality: str = "best", timeout: int = 30) -> dict | None:
    """
    POST /api/zip
    Gộp nhiều video thành 1 file ZIP duy nhất và trả về link stream ZIP.
    """
    try:
        resp = requests.post(
            ZIP_API,
            json={"urls": urls, "quality": quality},
            headers={"Content-Type": "application/json"},
            timeout=timeout,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"[ZIP ERROR] Lỗi khi gọi API {ZIP_API}: {e}")
        return None


def check_api_health(timeout: int = 10) -> dict | None:
    """
    GET /api/health
    Kiểm tra trạng thái hệ thống backend và hàng đợi.
    """
    try:
        resp = requests.get(HEALTH_API, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception as e:
        print(f"[HEALTH ERROR] Lỗi khi kiểm tra health {HEALTH_API}: {e}")
        return None


def select_best_video_format(formats: list[dict]) -> dict | None:
    """Chọn định dạng video tốt nhất từ danh sách formats trả về."""
    if not formats:
        return None

    # Lọc danh sách định dạng video có stream URL
    video_formats = [f for f in formats if f.get("type") == "video" and f.get("url")]

    if not video_formats:
        # Nếu không có format type == "video", lấy bất kỳ format nào có url
        valid_formats = [f for f in formats if f.get("url")]
        return valid_formats[0] if valid_formats else None

    # Ưu tiên mp4
    mp4_formats = [f for f in video_formats if f.get("ext", "").lower() == "mp4"]
    candidates = mp4_formats if mp4_formats else video_formats

    # Chọn file có dung lượng (filesize) lớn nhất nếu có thông tin
    sorted_candidates = sorted(
        candidates,
        key=lambda x: x.get("filesize") or 0,
        reverse=True
    )

    return sorted_candidates[0]


def format_filesize(num_bytes) -> str:
    """Định dạng dung lượng file cho dễ đọc (VD: 12.3MB)."""
    if not num_bytes:
        return ""
    size = float(num_bytes)
    for unit in ["B", "KB", "MB", "GB"]:
        if size < 1024:
            return f"{size:.0f}{unit}" if unit == "B" else f"{size:.1f}{unit}"
        size /= 1024
    return f"{size:.1f}TB"


def build_format_choices(formats: list[dict]) -> list[dict]:
    """
    Lọc và sắp xếp danh sách formats trả về từ /api/extract thành danh sách
    lựa chọn độ phân giải duy nhất (loại bỏ trùng label), kèm 1 lựa chọn audio tốt nhất (nếu có).
    """
    if not formats:
        return []

    valid_formats = [f for f in formats if f.get("url")]
    video_formats = [f for f in valid_formats if f.get("type") == "video"]
    audio_formats = [f for f in valid_formats if f.get("type") == "audio"]

    # Sắp xếp theo dung lượng giảm dần (proxy cho chất lượng khi thiếu thông tin resolution)
    video_formats.sort(key=lambda f: f.get("filesize") or 0, reverse=True)

    choices = []
    seen_labels = set()
    for f in video_formats:
        label = f.get("label") or f.get("ext") or "video"
        if label in seen_labels:
            continue
        seen_labels.add(label)
        choices.append(f)

    if audio_formats:
        audio_formats.sort(key=lambda f: f.get("filesize") or 0, reverse=True)
        best_audio = dict(audio_formats[0])
        best_audio["label"] = best_audio.get("label") or "Audio"
        choices.append(best_audio)

    return choices


def download_chosen_format(
    download_url: str,
    ext: str,
    title: str,
    output_dir: str = ".",
    log_callback=print,
) -> str | None:
    """Tải video theo 1 format (stream URL) cụ thể mà người dùng đã chọn."""
    try:
        timestamp = int(time.time())
        safe_title = re.sub(r'[\\/*?:"<>|]', "_", title or "video")[:40].strip() or "video"
        file_name = f"{safe_title}_{timestamp}.{ext or 'mp4'}"
        out_path = os.path.join(output_dir, file_name)

        log_callback(f"[VIDEO] Đang tiến hành tải video về: {out_path}")
        success = download_video_from_stream_url(download_url, out_path)

        if success and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            log_callback(f"[VIDEO SUCCESS] Tải thành công ({os.path.getsize(out_path)} bytes): {out_path}")
            return os.path.abspath(out_path)
        else:
            log_callback("[VIDEO ERROR] Tải video không thành công hoặc file bị rỗng.")
            return None
    except Exception as e:
        log_callback(f"[VIDEO ERROR] Lỗi khi tải theo định dạng đã chọn: {e}")
        return None


def download_video_from_stream_url(stream_url: str, output_path: str, timeout: int = 60) -> bool:
    """Tải video từ stream URL (/api/stream) về đĩa."""
    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    try:
        with requests.get(stream_url, stream=True, timeout=timeout) as res:
            res.raise_for_status()
            with open(output_path, "wb") as f:
                for chunk in res.iter_content(chunk_size=16384):
                    if chunk:
                        f.write(chunk)
        return True
    except Exception as e:
        print(f"[DOWNLOAD ERROR] Lỗi khi tải video stream: {e}")
        return False


def download_video(share_text_or_url: str, output_dir: str = ".", log_callback=print) -> str | None:
    """
    Trích xuất và tải video từ bất kỳ link chia sẻ / URL video nào bằng GenDownload API.
    Trả về đường dẫn tuyệt đối của file đã tải thành công, hoặc None nếu thất bại.
    """
    try:
        url = extract_url_from_text(share_text_or_url)
        if not url:
            log_callback("[VIDEO ERROR] Không tìm thấy URL hợp lệ trong văn bản.")
            return None

        log_callback(f"[VIDEO] Đang giải mã thông tin video từ: {url}")
        info = extract_video_info(url)

        if not info:
            log_callback("[VIDEO ERROR] Không lấy được thông tin video từ API gendownload.com")
            return None

        title = info.get("title", "video").strip()
        log_callback(f"[VIDEO] Tiêu đề: {title}")

        formats = info.get("formats", [])
        best_format = select_best_video_format(formats)

        if not best_format or not best_format.get("url"):
            log_callback("[VIDEO ERROR] Không tìm thấy link tải (stream URL) thích hợp.")
            return None

        download_url = best_format["url"]
        ext = best_format.get("ext", "mp4")
        label = best_format.get("label", "default")
        log_callback(f"[VIDEO] Chọn format: {label} ({ext}), URL: {download_url[:60]}...")

        # Tạo tên file hợp lệ
        timestamp = int(time.time())
        safe_title = re.sub(r'[\\/*?:"<>|]', '_', title)[:40].strip() or "video"
        file_name = f"{safe_title}_{timestamp}.{ext}"
        out_path = os.path.join(output_dir, file_name)

        log_callback(f"[VIDEO] Đang tiến hành tải video về: {out_path}")
        success = download_video_from_stream_url(download_url, out_path)

        if success and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            log_callback(f"[VIDEO SUCCESS] Tải thành công ({os.path.getsize(out_path)} bytes): {out_path}")
            return os.path.abspath(out_path)
        else:
            log_callback("[VIDEO ERROR] Tải video không thành công hoặc file bị rỗng.")
            return None

    except Exception as e:
        log_callback(f"[VIDEO ERROR] Lỗi không xác định: {e}")
        return None