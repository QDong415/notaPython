import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from db import history_context, insert_history_query, insert_reminder, insert_todo
from tasks import answer_history

log = logging.getLogger("uvicorn.error")


def apply_tasks(record_id, userid, tasks):
    ordered = sorted(tasks, key=lambda task: 1 if task.get("name") == "query_history" else 0)
    saved = []
    errors = []
    for task in ordered:
        try:
            stored = _apply_one(record_id, userid, task)
        except RuntimeError as exc:
            log.warning("tool %s failed record=%s: %s", task.get("name"), record_id, exc)
            errors.append(str(exc))
            continue
        if stored:
            saved.append(stored)
    if not saved and errors:
        raise RuntimeError(errors[0])
    return saved


def _apply_one(record_id, userid, task):
    name = task.get("name")
    args = task.get("arguments") or {}
    if name == "create_todo":
        title = str(args.get("title") or "").strip()
        if not title:
            return None
        item_id = insert_todo(userid, record_id, title)
        return {"name": name, "id": item_id, "arguments": {"title": title}}
    if name == "set_reminder":
        title = str(args.get("title") or "").strip()
        when_text = str(args.get("when") or "").strip()
        if not title:
            return None
        remind_at = _remind_at(args.get("remind_at")) or _remind_at_from_words(when_text)
        item_id = insert_reminder(userid, record_id, title, when_text, remind_at)
        return {
            "name": name,
            "id": item_id,
            "arguments": {"title": title, "when": when_text, "remind_at": remind_at or ""},
        }
    if name == "query_history":
        question = str(args.get("question") or "").strip()
        if not question:
            return None
        answer = answer_history(question, history_context(userid, record_id))
        item_id = insert_history_query(userid, record_id, question, answer)
        return {
            "name": name,
            "id": item_id,
            "arguments": {"question": question, "answer": answer},
        }
    if name == "note":
        return task
    return None


_CN_DIGIT = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_DAY_OFFSET = {"今天": 0, "今日": 0, "明天": 1, "明日": 1, "后天": 2, "大后天": 3}
_WHEN_PATTERN = re.compile(
    r"(大后天|后天|明天|明日|今天|今日)?"
    r"(凌晨|早上|上午|中午|下午|晚上|傍晚)?"
    r"(\d{1,2}|[零〇一二两三四五六七八九十]{1,3})点"
    r"(半|一刻|三刻)?"
)


def _remind_at_from_words(when_text):
    text = re.sub(r"\s+", "", str(when_text or ""))
    match = _WHEN_PATTERN.search(text)
    if not match or not match.group(1):
        return None
    day_word, period, hour_text, part = match.groups()
    hour = _cn_int(hour_text)
    if hour is None:
        return None
    minute = {"半": 30, "一刻": 15, "三刻": 45}.get(part, 0)
    hour = _adjust_hour(hour, period)
    if hour is None:
        return None
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    day = today + timedelta(days=_DAY_OFFSET[day_word])
    return datetime(day.year, day.month, day.day, hour, minute).strftime("%Y-%m-%d %H:%M:%S")


def _cn_int(text):
    if text.isdigit():
        return int(text)
    if text == "十":
        return 10
    if text.startswith("十") and len(text) == 2:
        return 10 + _CN_DIGIT.get(text[1], 0)
    if text.endswith("十") and len(text) == 2 and text[0] in _CN_DIGIT:
        return _CN_DIGIT[text[0]] * 10
    if len(text) == 3 and text[1] == "十":
        return _CN_DIGIT.get(text[0], 0) * 10 + _CN_DIGIT.get(text[2], 0)
    if len(text) == 1:
        return _CN_DIGIT.get(text)
    return None


def _adjust_hour(hour, period):
    if hour > 23:
        return None
    if period in ("下午", "晚上", "傍晚") and hour < 12:
        hour += 12
    if period == "中午" and 1 <= hour <= 10:
        hour += 12
    if period in ("凌晨", "晚上", "傍晚") and hour == 12:
        hour = 0
    if hour > 23:
        return None
    return hour


def _remind_at(value):
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    log.warning("ignore unparsed remind_at=%s", text[:80])
    return None
