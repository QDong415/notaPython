import logging
import os

import requests

log = logging.getLogger("nota")

STT_FORMAT = {
    "webm": "webm",
    "weba": "webm",
    "m4a": "m4a",
    "mp4": "m4a",
    "mp3": "mp3",
    "wav": "wav",
    "aac": "aac",
    "ogg": "ogg",
    "opus": "ogg",
    "flac": "flac",
}


def transcribe(data, ext, mime_type):
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    base = os.environ.get("OPENROUTER_API_URL", "").strip().rstrip("/")
    model = os.environ.get("OPENROUTER_ASR_MODEL", "qwen/qwen3-asr-1.7b").strip()
    audio_format = STT_FORMAT.get(ext, "")
    if not api_key or not base:
        raise RuntimeError("还没有 OpenRouter 配置")
    if not audio_format:
        raise RuntimeError("这个音频格式还不能转成文字")

    response = requests.post(
        base + "/audio/transcriptions",
        headers={"Authorization": "Bearer " + api_key},
        files={"file": (f"audio.{audio_format}", data, mime_type or "application/octet-stream")},
        data={"model": model, "language": "zh"},
        timeout=60,
    )
    payload = _json_or_none(response)
    if response.status_code < 200 or response.status_code >= 300:
        log.error(
            "asr failed status=%s body=%s",
            response.status_code,
            (response.text or "")[:300],
        )
        raise RuntimeError(_error_message(payload) or "语音转文字失败")

    text = ""
    if isinstance(payload, dict):
        text = str(payload.get("text") or payload.get("transcript") or "").strip()
    if not text:
        raise RuntimeError("没有识别出文字")
    return text, model


def _json_or_none(response):
    try:
        return response.json()
    except ValueError:
        return None


def _error_message(payload):
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or "")
    if isinstance(error, str):
        return error
    return str(payload.get("message") or "")
