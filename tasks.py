import json
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger("uvicorn.error")

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "create_todo",
            "description": "用户要记下的待办事项",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "待办内容"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_reminder",
            "description": "用户要设置的提醒",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "提醒内容"},
                    "when": {"type": "string", "description": "提醒时间，保留用户原来的说法"},
                    "remind_at": {
                        "type": "string",
                        "description": "换算后的北京时间，格式 YYYY-MM-DD HH:MM:SS。早上为上午，下午和晚上的 1 到 11 点加 12 小时。没有明确钟点时留空",
                    },
                },
                "required": ["title", "when", "remind_at"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_history",
            "description": "用户要查询以前说过的内容",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "要查的问题"},
                },
                "required": ["question"],
            },
        },
    },
]


def analyze(text):
    now = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M:%S")
    message = _complete(
        [
            {
                "role": "system",
                "content": (
                    f"你是 Nota。现在是北京时间 {now}。"
                    "根据用户说的话调用工具，把话拆成待办、提醒或历史查询。"
                    "只记录用户明确说过的事，可以同时调用多个工具。没有此类事项时不要调用工具。"
                    "设置提醒时，when 保留用户原话，remind_at 按这个当前时间换算成北京时间，格式 YYYY-MM-DD HH:MM:SS。"
                    "没有明确钟点时 remind_at 留空，不要猜测。"
                ),
            },
            {"role": "user", "content": text},
        ],
        TOOLS,
    )
    return _tasks_from_message(message)


def answer_history(question, context):
    if not str(context or "").strip():
        return "没有找到以前的记录。"
    now = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%d %H:%M")
    message = _complete(
        [
            {
                "role": "system",
                "content": (
                    f"现在是北京时间 {now}。只根据给出的记录回答，不要编造没出现过的话。"
                    "「10 分钟前」「刚才」这类说法按大约范围理解，不要要求精确到同一分钟。"
                    "把这个范围里说过的原话列出来。范围里没有时，说出最接近的几条，并说明是几分钟前。"
                    "完全没有任何记录时才说没找到。用简短中文。"
                ),
            },
            {"role": "user", "content": f"记录：\n{context}\n\n问题：{question}"},
        ]
    )
    return _message_text(message) or "没有找到以前的记录。"


def _complete(messages, tools=None):
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    base = os.environ.get("OPENROUTER_API_URL", "").strip().rstrip("/")
    model = os.environ.get("OPENROUTER_TASK_MODEL", "x-ai/grok-4.20").strip()
    if not api_key or not base:
        raise RuntimeError("还没有 OpenRouter 配置")
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": 800,
        "reasoning": {"enabled": False},
    }
    if tools is not None:
        body["tools"] = tools
        body["tool_choice"] = "auto"
    response = requests.post(
        base + "/chat/completions",
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
        },
        json=body,
        timeout=60,
    )
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if response.status_code < 200 or response.status_code >= 300:
        log.error("task model failed status=%s body=%s", response.status_code, (response.text or "")[:300])
        raise RuntimeError(_error_message(payload) or "分析失败")
    if isinstance(payload, dict):
        choices = payload.get("choices") or []
        if choices and isinstance(choices[0], dict):
            return choices[0].get("message") or {}
    return {}


def _message_text(message):
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("text"):
                parts.append(str(part["text"]))
        return "".join(parts).strip()
    return ""


def _tasks_from_message(message):
    tasks = []
    for call in message.get("tool_calls") or []:
        if not isinstance(call, dict):
            continue
        function = call.get("function") or {}
        name = str(function.get("name") or "").strip()
        if not name:
            continue
        raw = function.get("arguments")
        if isinstance(raw, str):
            try:
                arguments = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                arguments = {"raw": raw}
        elif isinstance(raw, dict):
            arguments = raw
        else:
            arguments = {}
        tasks.append({"name": name, "arguments": arguments})
    if tasks:
        return tasks
    content = message.get("content")
    if isinstance(content, str) and content.strip():
        return [{"name": "note", "arguments": {"text": content.strip()}}]
    return []


def _error_message(payload):
    if not isinstance(payload, dict):
        return ""
    error = payload.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or "")
    if isinstance(error, str):
        return error
    return ""
