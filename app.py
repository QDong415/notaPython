import logging
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import BackgroundTasks, FastAPI, File, Form, UploadFile
from pydantic import BaseModel

from db import (
    authenticate,
    get_audio,
    insert_audio,
    insert_text,
    list_audios,
    list_queries,
    list_reminders,
    list_todos,
    usage_today,
    user_exists,
)
from worker import process_audio, process_text

log = logging.getLogger("nota")

MAX_BYTES = 20 * 1024 * 1024
ALLOWED_EXT = {
    "webm",
    "weba",
    "m4a",
    "mp3",
    "mp4",
    "wav",
    "aac",
    "ogg",
    "opus",
    "amr",
    "caf",
    "3gp",
}
MIME_EXT = {
    "audio/webm": "webm",
    "video/webm": "webm",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/aac": "aac",
    "audio/ogg": "ogg",
    "audio/opus": "opus",
    "audio/amr": "amr",
    "audio/3gpp": "3gp",
    "video/mp4": "mp4",
}

app = FastAPI()


def load_env():
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(Path(__file__).with_name(".env"))


load_env()


def fail(message):
    return {"code": 0, "message": message, "data": None}


def qiniu_config():
    import os

    bucket = os.environ.get("QINIU_BUCKET", "").strip()
    base = os.environ.get("QINIU_HTTP", "").strip()
    access_key = os.environ.get("QINIU_AK", "").strip()
    secret_key = os.environ.get("QINIU_SK", "").strip()
    if not all((access_key, secret_key, bucket, base)):
        return None
    return access_key, secret_key, bucket, base


def choose_ext(filename, content_type):
    suffix = Path(Path(filename or "").name).suffix.lower().lstrip(".")
    if suffix in ALLOWED_EXT:
        return suffix
    mime = (content_type or "").split(";")[0].strip().lower()
    return MIME_EXT.get(mime, "")


def upload_to_qiniu(data, key, mime_type):
    config = qiniu_config()
    if config is None:
        raise RuntimeError("服务端还没有七牛配置")
    access_key, secret_key, bucket, base = config
    try:
        from qiniu import Auth, put_data
    except ImportError as exc:
        raise RuntimeError("服务器还没安装七牛依赖") from exc

    token = Auth(access_key, secret_key).upload_token(bucket, key, 3600)
    _ret, info = put_data(token, key, data, mime_type=mime_type or "application/octet-stream")
    status = getattr(info, "status_code", None)
    if status != 200:
        detail = getattr(info, "text_body", "") or getattr(info, "error", "")
        log.error("qiniu upload failed status=%s body=%s", status, str(detail)[:300])
        raise RuntimeError("上传到七牛失败")
    return base.rstrip("/") + "/" + quote(key, safe="/")


@app.get("/ping")
def ping():
    return {"code": 1, "message": "nota ok", "data": {"runtime": "python"}}


class LoginIn(BaseModel):
    account: str = ""
    password: str = ""


class TextIn(BaseModel):
    userid: int = 0
    text: str = ""


@app.post("/login")
def login(body: LoginIn):
    account = body.account.strip()
    if not account or not body.password:
        return fail("请填写账号和密码")
    try:
        user = authenticate(account, body.password)
    except RuntimeError as exc:
        return fail(str(exc))
    if not user:
        return fail("账号或密码不对")
    return {"code": 1, "message": "ok", "data": user}


@app.get("/records")
def records(userid: int = 0):
    if userid < 1:
        return fail("请先登录")
    try:
        rows = list_audios(userid)
    except RuntimeError as exc:
        return fail(str(exc))
    return {"code": 1, "message": "ok", "data": rows}


@app.get("/todos")
def todos(userid: int = 0):
    if userid < 1:
        return fail("请先登录")
    try:
        rows = list_todos(userid)
    except RuntimeError as exc:
        return fail(str(exc))
    return {"code": 1, "message": "ok", "data": rows}


@app.get("/reminders")
def reminders(userid: int = 0):
    if userid < 1:
        return fail("请先登录")
    try:
        rows = list_reminders(userid)
    except RuntimeError as exc:
        return fail(str(exc))
    return {"code": 1, "message": "ok", "data": rows}


@app.get("/queries")
def queries(userid: int = 0):
    if userid < 1:
        return fail("请先登录")
    try:
        rows = list_queries(userid)
    except RuntimeError as exc:
        return fail(str(exc))
    return {"code": 1, "message": "ok", "data": rows}


@app.get("/usage")
def usage(userid: int = 0):
    if userid < 1:
        return fail("请先登录")
    try:
        data = usage_today(userid)
    except RuntimeError as exc:
        return fail(str(exc))
    return {"code": 1, "message": "ok", "data": data}


@app.get("/record")
def record(record_id: int = 0, userid: int = 0):
    if userid < 1 or record_id < 1:
        return fail("没有这条记录")
    try:
        row = get_audio(record_id, userid)
    except RuntimeError as exc:
        return fail(str(exc))
    if not row:
        return fail("没有这条记录")
    return {"code": 1, "message": "ok", "data": row}


@app.post("/text")
def submit_text(body: TextIn, background: BackgroundTasks):
    text = body.text.strip()
    if body.userid < 1:
        return fail("请先登录")
    if not text:
        return fail("请输入内容")
    if len(text) > 2000:
        return fail("文字不能超过 2000 字")
    try:
        if not user_exists(body.userid):
            return fail("用户不存在")
        record_id = insert_text(body.userid, text)
    except RuntimeError as exc:
        return fail(str(exc))
    background.add_task(process_text, record_id, text)
    data = {"id": record_id, "status": "analyzing", "text": text}
    data.update(_usage_data(body.userid))
    return {"code": 1, "message": "accepted", "data": data}


@app.post("/audio")
async def upload_audio(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    userid: int = Form(0),
):
    if userid < 1:
        return fail("请先登录")
    ext = choose_ext(file.filename, file.content_type)
    if not ext:
        return fail("只接收音频文件")

    data = await file.read(MAX_BYTES + 1)
    if not data:
        return fail("没有音频内容")
    if len(data) > MAX_BYTES:
        return fail("音频不能超过 20MB")

    try:
        if not user_exists(userid):
            return fail("用户不存在")
        mime_type = (file.content_type or "").split(";")[0].strip()
        record_id = insert_audio(userid, mime_type, len(data))
    except RuntimeError as exc:
        return fail(str(exc))

    key = f"nota/audio/{datetime.now().strftime('%Y%m%d')}/{uuid.uuid4().hex}.{ext}"
    background.add_task(process_audio, record_id, data, ext, mime_type, key)
    payload = {"id": record_id, "status": "transcribing"}
    payload.update(_usage_data(userid))
    return {"code": 1, "message": "accepted", "data": payload}


def _usage_data(userid):
    try:
        return {"usage_today": usage_today(userid)["count"]}
    except RuntimeError:
        return {}
