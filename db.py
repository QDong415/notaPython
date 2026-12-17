import json
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

log = logging.getLogger("uvicorn.error")


def authenticate(account, password):
    row = _query(
        "SELECT userid, account, password FROM `user` WHERE account = %s LIMIT 1",
        (account.strip(),),
        "one",
    )
    if not row or row.get("password") != password:
        return None
    return {"userid": int(row["userid"]), "account": row["account"]}


def user_exists(userid):
    row = _query("SELECT userid FROM `user` WHERE userid = %s LIMIT 1", (userid,), "one")
    return row is not None


def insert_text(userid, text):
    return _query(
        """
        INSERT INTO audio_record (userid, transcript, mime_type, byte_size, status)
        VALUES (%s, %s, 'text/plain', %s, 'analyzing')
        """,
        (userid, text, len(text.encode("utf-8"))),
        "insert",
    )


def insert_audio(userid, mime_type, byte_size):
    return _query(
        """
        INSERT INTO audio_record (userid, mime_type, byte_size, status)
        VALUES (%s, %s, %s, 'transcribing')
        """,
        (userid, mime_type, byte_size),
        "insert",
    )


def update_qiniu(record_id, qiniu_key, audio_url):
    _query(
        "UPDATE audio_record SET qiniu_key = %s, audio_url = %s WHERE id = %s",
        (qiniu_key, audio_url, record_id),
    )


def mark_analyzing(record_id, transcript, asr_model):
    _query(
        """
        UPDATE audio_record
        SET transcript = %s, asr_model = %s, status = 'analyzing', error_message = ''
        WHERE id = %s
        """,
        (transcript, asr_model, record_id),
    )


def mark_asr_fail(record_id, message):
    _query(
        "UPDATE audio_record SET status = 'asr_fail', error_message = %s WHERE id = %s",
        (message[:500], record_id),
    )


def mark_done(record_id, tasks):
    payload = json.dumps(tasks, ensure_ascii=False)
    _query(
        """
        UPDATE audio_record
        SET tasks_json = %s, status = 'done', error_message = ''
        WHERE id = %s
        """,
        (payload, record_id),
    )


def mark_task_fail(record_id, message):
    _query(
        "UPDATE audio_record SET status = 'task_fail', error_message = %s WHERE id = %s",
        (message[:500], record_id),
    )


def record_userid(record_id):
    row = _query("SELECT userid FROM audio_record WHERE id = %s LIMIT 1", (record_id,), "one")
    if not row:
        raise RuntimeError("没有这条记录")
    return int(row["userid"])


def insert_todo(userid, record_id, title):
    return _query(
        "INSERT INTO todo_item (userid, record_id, title) VALUES (%s, %s, %s)",
        (userid, record_id, title[:500]),
        "insert",
    )


def insert_reminder(userid, record_id, title, when_text, remind_at):
    return _query(
        """
        INSERT INTO reminder (userid, record_id, title, when_text, remind_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (userid, record_id, title[:500], when_text[:200], remind_at),
        "insert",
    )


def insert_history_query(userid, record_id, question, answer):
    return _query(
        "INSERT INTO history_query (userid, record_id, question, answer) VALUES (%s, %s, %s, %s)",
        (userid, record_id, question[:500], answer),
        "insert",
    )


def list_todos(userid):
    rows = _query(
        """
        SELECT id, title, done, created_at
        FROM todo_item
        WHERE userid = %s
        ORDER BY id DESC
        LIMIT 50
        """,
        (userid,),
        "all",
    )
    return [
        {
            "id": int(row["id"]),
            "title": row["title"],
            "done": int(row["done"]),
            "created_at": _stamp(row.get("created_at")),
        }
        for row in rows
    ]


def list_reminders(userid):
    rows = _query(
        """
        SELECT id, title, when_text, remind_at, created_at
        FROM reminder
        WHERE userid = %s
        ORDER BY id DESC
        LIMIT 50
        """,
        (userid,),
        "all",
    )
    return [
        {
            "id": int(row["id"]),
            "title": row["title"],
            "when_text": row["when_text"],
            "remind_at": _stamp(row.get("remind_at"), with_seconds=True),
            "created_at": _stamp(row.get("created_at")),
        }
        for row in rows
    ]


def list_queries(userid):
    rows = _query(
        """
        SELECT id, question, answer, created_at
        FROM history_query
        WHERE userid = %s
        ORDER BY id DESC
        LIMIT 50
        """,
        (userid,),
        "all",
    )
    return [
        {
            "id": int(row["id"]),
            "question": row["question"],
            "answer": row.get("answer") or "",
            "created_at": _stamp(row.get("created_at")),
        }
        for row in rows
    ]


def history_context(userid, record_id):
    now = datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    lines = [f"现在是北京时间 {now.strftime('%Y-%m-%d %H:%M')}"]
    audios = _query(
        """
        SELECT created_at, transcript
        FROM audio_record
        WHERE userid = %s AND id <> %s AND transcript IS NOT NULL AND transcript <> ''
        ORDER BY id DESC
        LIMIT 20
        """,
        (userid, record_id),
        "all",
    )
    for row in audios:
        stamp = _stamp(row.get("created_at"))
        lines.append(f"{stamp}（{_ago(row.get('created_at'), now)}）说过：{row.get('transcript')}")
    for row in list_todos(userid):
        lines.append(f"{row['created_at']}（{_ago(row['created_at'], now)}）待办：{row['title']}")
    for row in list_reminders(userid):
        clock = f" {row['remind_at']}" if row["remind_at"] else ""
        lines.append(
            f"{row['created_at']}（{_ago(row['created_at'], now)}）提醒：{row['title']} {row['when_text']}{clock}"
        )
    return "\n".join(lines)[:6000]


def usage_today(userid):
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    row = _query(
        """
        SELECT COUNT(*) AS total
        FROM audio_record
        WHERE userid = %s AND created_at >= %s
        """,
        (userid, start.strftime("%Y-%m-%d %H:%M:%S")),
        "one",
    )
    total = int(row["total"]) if row else 0
    return {"count": total, "day": now.strftime("%Y-%m-%d")}


def list_audios(userid):
    rows = _query(
        """
        SELECT id, userid, audio_url, transcript, tasks_json, status, error_message, created_at
        FROM audio_record
        WHERE userid = %s
        ORDER BY id DESC
        LIMIT 50
        """,
        (userid,),
        "all",
    )
    return [_public(row) for row in rows]


def get_audio(record_id, userid):
    row = _query(
        """
        SELECT id, userid, audio_url, transcript, tasks_json, status, error_message, created_at
        FROM audio_record
        WHERE id = %s AND userid = %s
        LIMIT 1
        """,
        (record_id, userid),
        "one",
    )
    if not row:
        return None
    return _public(row)


def _ago(value, now):
    moment = value
    if isinstance(value, str):
        try:
            moment = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            try:
                moment = datetime.strptime(value, "%Y-%m-%d %H:%M")
            except ValueError:
                return "时间不明"
    if not hasattr(moment, "strftime"):
        return "时间不明"
    if getattr(moment, "tzinfo", None):
        moment = moment.replace(tzinfo=None)
    minutes = int((now - moment).total_seconds() // 60)
    if minutes < 1:
        return "刚刚"
    if minutes < 60:
        return f"{minutes} 分钟前"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} 小时前"
    return f"{hours // 24} 天前"


def _stamp(value, with_seconds=False):
    if hasattr(value, "strftime"):
        fmt = "%Y-%m-%d %H:%M:%S" if with_seconds else "%Y-%m-%d %H:%M"
        return value.strftime(fmt)
    return value or ""


def _public(row):
    created = _stamp(row.get("created_at"))
    tasks = []
    raw = row.get("tasks_json")
    if raw:
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = []
        if isinstance(parsed, list):
            tasks = parsed
    return {
        "id": int(row["id"]),
        "userid": int(row["userid"]),
        "status": row.get("status") or "",
        "transcript": row.get("transcript") or "",
        "tasks": tasks,
        "error_message": row.get("error_message") or "",
        "audio_url": row.get("audio_url") or "",
        "created_at": created or "",
    }


def _query(sql, args, mode="none"):
    try:
        import pymysql
    except ImportError as exc:
        raise RuntimeError("服务器还没安装数据库依赖") from exc

    user = os.environ.get("MYSQL_USER", "").strip()
    password = os.environ.get("MYSQL_PASSWORD", "")
    database = os.environ.get("MYSQL_DATABASE", "").strip()
    if not user or not password or not database:
        raise RuntimeError("数据库配置不完整")

    host = os.environ.get("MYSQL_HOST", "localhost").strip() or "localhost"
    kwargs = {
        "user": user,
        "password": password,
        "database": database,
        "charset": "utf8mb4",
        "autocommit": True,
        "connect_timeout": 5,
        "cursorclass": pymysql.cursors.DictCursor,
    }
    socket_path = os.environ.get("MYSQL_UNIX_SOCKET", "/var/run/mysqld/mysqld.sock").strip()
    if host == "localhost" and socket_path:
        kwargs["unix_socket"] = socket_path
    else:
        kwargs["host"] = host
        kwargs["port"] = int(os.environ.get("MYSQL_PORT", "3306"))

    connection = pymysql.connect(**kwargs)
    try:
        with connection.cursor() as cursor:
            cursor.execute(sql, args)
            if mode == "one":
                return cursor.fetchone()
            if mode == "all":
                return cursor.fetchall()
            if mode == "insert":
                return int(cursor.lastrowid)
            return None
    except Exception:
        log.exception("database query failed")
        raise RuntimeError("数据库读写失败")
    finally:
        connection.close()
