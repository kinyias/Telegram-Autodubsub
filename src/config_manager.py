import os
import json
from copy import deepcopy

DEFAULT_DEVICE = {
    "aid": "359289",
    "app_name": "CapCut",
    "appvr": "9.0.0",
    "version_name": "9.0.0",
    "version_code": "9.0.0",
    "channel": "capcutpc_0",
    "device_platform": "windows",
    "device_type": "",
    "device_brand": "Dell Inc.",
    "os_version": "10.0.19045",
    "device_id": "",
    "iid": "",
    "region": "VN",
    "loc": "VN",
    "lan": "en",
    "pf": "4",
    "tdid": "",
}

SRC_DIR = os.path.dirname(os.path.abspath(__file__)).replace("\\", "/")
RESOURCES_DIR = os.path.join(SRC_DIR, "resources").replace("\\", "/")
TEMP_AUDIO_DIR = os.path.join(SRC_DIR, "output", "temp_audio").replace("\\", "/")
DEFAULT_OUTPUT_DIR = os.path.join(SRC_DIR, "output").replace("\\", "/")

CONFIG_FILE = os.path.join(RESOURCES_DIR, "config.json").replace("\\", "/")
VOICE_JSON_PATH = os.path.join(RESOURCES_DIR, "Voice.json").replace("\\", "/")
VOICE_CAPCUT_JSON = os.path.join(RESOURCES_DIR, "Voice_capcutTTS.json").replace("\\", "/")
VOICE_VIENEU_JSON = os.path.join(RESOURCES_DIR, "Voice_vieNeuTTS.json").replace("\\", "/")

os.makedirs(RESOURCES_DIR, exist_ok=True)
os.makedirs(TEMP_AUDIO_DIR, exist_ok=True)
os.makedirs(DEFAULT_OUTPUT_DIR, exist_ok=True)

DEFAULT_SPEED_CONFIG = {
    "audio_speed": 1.0,
    "sync_video_speed": True,
    "video_speed": 1.0
}

DEFAULT_STT_CONFIG = {
    "stt_lang": "zh",
    "model_size": "large-v3-turbo",
    "device": "auto"
}

DEFAULT_TRANSLATOR_CONFIG = {
    "do_translate": True,
    "provider": "openai",
    "gemini_api_key": "",
    "gemini_model": "gemini-3.6-flash",
    "openai_base_url": "http://localhost:20128/v1",
    "openai_api_key": "",
    "openai_model": "gemini",
    "prompt_style": "Dịch sang tiếng Việt chuẩn, tự nhiên, mượt mà và hợp ngữ cảnh.",
    "batch_size": 50
}

DEFAULT_VOICE_CONFIG = {
    "voice_type": "BV074_streaming",
    "resource_id": "7102355709945188865",
    "display_name": "Cô Gái Hoạt Ngôn",
    "voice": "Phạm Tuyên",
    "tts_speed": 1.0,
    "tts_batch": 100
}

DEFAULT_RENDER_CONFIG = {
    "audio_mode": "duck",
    "orig_vol": 0.3,
    "voice_vol": 1.0,
    "sub_mode": "hardsub",
    "sub_color": "Vàng (Yellow)",
    "sub_fontsize": 20,
    "sub_font": "Arial",
    "sub_max_words": 8,
    "do_blur_orig": True,
    "output_file": "",
    "max_frames_detect_subs": 30
}

DEFAULT_CONFIG = {
    "output_dir": DEFAULT_OUTPUT_DIR,
    "temp_audio_dir": TEMP_AUDIO_DIR,
    "stt_engine": "faster_whisper",
    "tts_engine": "capcut",
    "device": deepcopy(DEFAULT_DEVICE),
    "speed": deepcopy(DEFAULT_SPEED_CONFIG),
    "stt": deepcopy(DEFAULT_STT_CONFIG),
    "translator": deepcopy(DEFAULT_TRANSLATOR_CONFIG),
    "voice": deepcopy(DEFAULT_VOICE_CONFIG),
    "render": deepcopy(DEFAULT_RENDER_CONFIG)
}


def load_env_file():
    """Load .env file if present (checking src/ and project root)."""
    env_paths = [
        os.path.join(SRC_DIR, ".env").replace("\\", "/"),
        os.path.join(os.path.dirname(SRC_DIR), ".env").replace("\\", "/")
    ]
    for env_path in env_paths:
        if os.path.exists(env_path):
            try:
                from dotenv import load_dotenv
                load_dotenv(env_path, override=True)
            except ImportError:
                try:
                    with open(env_path, "r", encoding="utf-8") as f:
                        for line in f:
                            line = line.strip()
                            if line and not line.startswith("#") and "=" in line:
                                k, v = line.split("=", 1)
                                k = k.strip()
                                v = v.strip().strip("'\"")
                                os.environ[k] = v
                except Exception:
                    pass


load_env_file()


def _apply_env_overrides(cfg):
    """Apply environment variables to translator/douyin config if present."""
    if "translator" in cfg and isinstance(cfg["translator"], dict):
        trans = cfg["translator"]
        if os.getenv("OPENAI_API_KEY"):
            trans["openai_api_key"] = os.getenv("OPENAI_API_KEY")
        if os.getenv("GEMINI_API_KEY"):
            trans["gemini_api_key"] = os.getenv("GEMINI_API_KEY")
        if os.getenv("OPENAI_BASE_URL"):
            trans["openai_base_url"] = os.getenv("OPENAI_BASE_URL")
        if os.getenv("TRANSLATOR_PROVIDER"):
            trans["provider"] = os.getenv("TRANSLATOR_PROVIDER")
    if os.getenv("DOUYIN_COOKIE"):
        cfg["douyin_cookie"] = os.getenv("DOUYIN_COOKIE")
    return cfg


def _deep_merge_defaults(data, defaults):
    """Ensure missing keys exist in data."""
    updated = False
    for k, v in defaults.items():
        if k not in data:
            data[k] = deepcopy(v)
            updated = True
        elif isinstance(v, dict) and isinstance(data[k], dict):
            if _deep_merge_defaults(data[k], v):
                updated = True
    return updated


def load_config():
    load_env_file()
    if not os.path.exists(CONFIG_FILE) or os.path.getsize(CONFIG_FILE) == 0:
        save_config(DEFAULT_CONFIG)
        return _apply_env_overrides(deepcopy(DEFAULT_CONFIG))

        save_config(DEFAULT_CONFIG)
        return _apply_env_overrides(deepcopy(DEFAULT_CONFIG))

    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as fp:
            data = json.load(fp)
            if not isinstance(data, dict):
                save_config(DEFAULT_CONFIG)
                return _apply_env_overrides(deepcopy(DEFAULT_CONFIG))

            updated = _deep_merge_defaults(data, DEFAULT_CONFIG)
            if updated:
                save_config(data)
            return _apply_env_overrides(data)
    except Exception as e:
        print(f"[Config Warning] Error loading {CONFIG_FILE}: {e}. Resetting to defaults.")
        save_config(DEFAULT_CONFIG)
        return _apply_env_overrides(deepcopy(DEFAULT_CONFIG))


def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as fp:
            json.dump(cfg, fp, indent=2, ensure_ascii=False)
        return True
    except Exception as e:
        print(f"[Config Error] Failed to save {CONFIG_FILE}: {e}")
        return False


def load_stt_engine():
    cfg = load_config()
    return cfg.get("stt_engine", "faster_whisper")


def save_stt_engine(engine_name):
    cfg = load_config()
    cfg["stt_engine"] = engine_name
    return save_config(cfg)


def load_tts_engine():
    cfg = load_config()
    return cfg.get("tts_engine", "capcut")


def save_tts_engine(engine_name):
    cfg = load_config()
    cfg["tts_engine"] = engine_name
    return save_config(cfg)


def load_speed_config():
    cfg = load_config()
    return cfg.get("speed", deepcopy(DEFAULT_SPEED_CONFIG))


def save_speed_config(speed_cfg):
    cfg = load_config()
    cfg["speed"] = speed_cfg
    return save_config(cfg)


def load_stt_config():
    cfg = load_config()
    return cfg.get("stt", deepcopy(DEFAULT_STT_CONFIG))


def save_stt_config(stt_cfg):
    cfg = load_config()
    cfg["stt"] = stt_cfg
    return save_config(cfg)


def load_translator_config():
    cfg = load_config()
    return cfg.get("translator", deepcopy(DEFAULT_TRANSLATOR_CONFIG))


def save_translator_config(trans_cfg):
    cfg = load_config()
    cfg["translator"] = trans_cfg
    return save_config(cfg)


def load_voice_config():
    cfg = load_config()
    return cfg.get("voice", deepcopy(DEFAULT_VOICE_CONFIG))


def save_voice_config(voice_cfg):
    cfg = load_config()
    cfg["voice"] = voice_cfg
    return save_config(cfg)


def load_voices_by_engine(tts_engine="capcut"):
    if tts_engine == "capcut":
        json_path = VOICE_CAPCUT_JSON
        fallback_json = VOICE_JSON_PATH
        if not os.path.exists(json_path) and os.path.exists(fallback_json):
            json_path = fallback_json
        if os.path.exists(json_path) and os.path.getsize(json_path) > 0:
            try:
                with open(json_path, "r", encoding="utf-8") as fp:
                    voices = json.load(fp)
                    if isinstance(voices, list):
                        vi_voices = [v for v in voices if isinstance(v, dict) and (v.get("lan") == "vi" or v.get("lang") == "vi-VN")]
                        return vi_voices if vi_voices else voices
            except Exception as e:
                print(f"[Config Warning] Error reading {json_path}: {e}")
        return []
    else:
        json_path = VOICE_VIENEU_JSON
        if os.path.exists(json_path) and os.path.getsize(json_path) > 0:
            try:
                with open(json_path, "r", encoding="utf-8") as fp:
                    voices = json.load(fp)
                    if isinstance(voices, list) and voices:
                        return voices
            except Exception as e:
                print(f"[Config Warning] Error reading {json_path}: {e}")
        return [
            {"voice": "Phạm Tuyên", "display_name": "Phạm Tuyên"},
            {"voice": "Ngọc Huyền", "display_name": "Ngọc Huyền"}
        ]


def load_render_config():
    cfg = load_config()
    return cfg.get("render", deepcopy(DEFAULT_RENDER_CONFIG))


def save_render_config(render_cfg):
    cfg = load_config()
    cfg["render"] = render_cfg
    return save_config(cfg)


def load_all_configs():
    cfg = load_config()
    return {
        "core": cfg,
        "stt_engine": cfg.get("stt_engine", "faster_whisper"),
        "tts_engine": cfg.get("tts_engine", "capcut"),
        "speed": cfg.get("speed", deepcopy(DEFAULT_SPEED_CONFIG)),
        "stt": cfg.get("stt", deepcopy(DEFAULT_STT_CONFIG)),
        "translator": cfg.get("translator", deepcopy(DEFAULT_TRANSLATOR_CONFIG)),
        "voice": cfg.get("voice", deepcopy(DEFAULT_VOICE_CONFIG)),
        "render": cfg.get("render", deepcopy(DEFAULT_RENDER_CONFIG))
    }


def get_output_dir(cfg=None):
    if cfg is None:
        cfg = load_config()
    path = cfg.get("output_dir", DEFAULT_OUTPUT_DIR)
    return path.replace("\\", "/")


def get_device(cfg=None):
    if cfg is None:
        cfg = load_config()
    return cfg.get("device", DEFAULT_DEVICE)
