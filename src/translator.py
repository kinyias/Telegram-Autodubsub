import json
import re
import requests


def translate_batch_gemini(api_key, model_name, prompt_text):
    if not api_key:
        raise ValueError("Vui lòng nhập API Key cho Gemini!")
    if not model_name:
        model_name = "gemini-3.6-flash"

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
    headers = {"Content-Type": "application/json"}
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt_text}
                ]
            }
        ]
    }

    resp = requests.post(url, headers=headers, json=payload, timeout=60)
    resp.encoding = "utf-8"
    if resp.status_code != 200:
        raise RuntimeError(f"Gemini API Error (HTTP {resp.status_code}): {resp.text}")

    try:
        data = resp.json()
    except Exception as e:
        raise RuntimeError(f"Lỗi parse JSON từ Gemini API (HTTP {resp.status_code}): {e} - Response: '{resp.text}'")

    try:
        candidates = data.get("candidates", [])
        if not candidates:
            raise RuntimeError(f"Gemini API không trả về kết quả: {data}")
        parts = candidates[0].get("content", {}).get("parts", [])
        if not parts:
            raise RuntimeError(f"Gemini API phản hồi rỗng: {data}")
        return parts[0].get("text", "")
    except Exception as e:
        raise RuntimeError(f"Lỗi đọc dữ liệu từ Gemini API: {e} - Response: {resp.text}")


def translate_batch_openai(base_url, api_key, model_name, prompt_text):
    if not base_url:
        base_url = "https://api.openai.com/v1"
    base_url = base_url.rstrip("/")
    url = f"{base_url}/chat/completions"

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    if not model_name:
        model_name = "gpt-4o-mini"

    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": "You are a professional subtitle translator. Translate text accurately, preserving line index format strictly."},
            {"role": "user", "content": prompt_text}
        ],
        "temperature": 0.3,
        "stream": True
    }

    resp = requests.post(url, headers=headers, json=payload, timeout=60)
    resp.encoding = "utf-8"

    if resp.status_code != 200:
        raise RuntimeError(f"OpenAI API Error (HTTP {resp.status_code}): {resp.text}")

    try:
        data = resp.json()
        choices = data.get("choices", [])
        if choices:
            msg = choices[0].get("message", {})
            if "content" in msg and msg["content"] is not None:
                return msg["content"]
            delta = choices[0].get("delta", {})
            if "content" in delta and delta["content"] is not None:
                return delta["content"]
    except Exception:
        pass

    raw_text = resp.text.strip()
    if "data:" in raw_text:
        content_pieces = []
        for line in raw_text.splitlines():
            line_str = line.strip()
            if not line_str or line_str.startswith(":") or line_str == "data: [DONE]":
                continue
            if line_str.startswith("data:"):
                json_str = line_str[5:].strip()
                if not json_str or json_str == "[DONE]":
                    continue
                try:
                    chunk = json.loads(json_str)
                    choices = chunk.get("choices", [])
                    if choices:
                        delta = choices[0].get("delta", {})
                        piece = delta.get("content", "")
                        if not piece:
                            msg = choices[0].get("message", {})
                            piece = msg.get("content", "")
                        if piece:
                            content_pieces.append(piece)
                except Exception:
                    continue
        if content_pieces:
            return "".join(content_pieces)

    raise RuntimeError(f"Lỗi đọc dữ liệu từ OpenAI API (HTTP {resp.status_code}): {resp.text}")


def parse_ai_translation_response(raw_response, expected_segments):
    translated_map = {}
    lines = raw_response.strip().splitlines()

    for line in lines:
        line_str = line.strip()
        if not line_str:
            continue
        match = re.match(r"^(?:\[?(\d+)\]?[\:\.-]|\b(\d+)[\:\.-])\s*(.+)$", line_str)
        if match:
            idx_str = match.group(1) or match.group(2)
            idx = int(idx_str)
            text = match.group(3).strip()
            translated_map[idx] = text

    result = {}
    for seg in expected_segments:
        idx = seg["index"]
        if idx in translated_map and translated_map[idx]:
            result[idx] = translated_map[idx]
        else:
            result[idx] = seg["text"]

    return result
