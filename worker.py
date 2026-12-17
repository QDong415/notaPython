import logging
from concurrent.futures import ThreadPoolExecutor

from apply import apply_tasks
from asr import transcribe
from db import mark_analyzing, mark_asr_fail, mark_done, mark_task_fail, record_userid, update_qiniu
from tasks import analyze

log = logging.getLogger("uvicorn.error")


def process_text(record_id, text):
    try:
        tasks = analyze(text)
    except RuntimeError as exc:
        mark_task_fail(record_id, str(exc))
        return
    except Exception:
        log.exception("analyze text %s failed", record_id)
        try:
            mark_task_fail(record_id, "分析失败")
        except Exception:
            log.exception("mark text interrupt failed id=%s", record_id)
        return
    _save_tasks(record_id, tasks)


def process_audio(record_id, data, ext, mime_type, qiniu_key):
    try:
        _process(record_id, data, ext, mime_type, qiniu_key)
    except Exception:
        log.exception("process audio %s failed", record_id)
        try:
            mark_task_fail(record_id, "处理中断")
        except Exception:
            log.exception("mark interrupt failed id=%s", record_id)


def _process(record_id, data, ext, mime_type, qiniu_key):
    with ThreadPoolExecutor(max_workers=2) as pool:
        pool.submit(_backup, record_id, data, mime_type, qiniu_key)
        asr_future = pool.submit(transcribe, data, ext, mime_type)
        try:
            transcript, asr_model = asr_future.result()
        except RuntimeError as exc:
            mark_asr_fail(record_id, str(exc))
            return
        except Exception:
            log.exception("asr crashed id=%s", record_id)
            mark_asr_fail(record_id, "语音转文字失败")
            return

        mark_analyzing(record_id, transcript, asr_model)
        try:
            tasks = analyze(transcript)
        except RuntimeError as exc:
            mark_task_fail(record_id, str(exc))
            return
        except Exception:
            log.exception("analyze crashed id=%s", record_id)
            mark_task_fail(record_id, "分析失败")
            return
        _save_tasks(record_id, tasks)


def _save_tasks(record_id, tasks):
    try:
        saved = apply_tasks(record_id, record_userid(record_id), tasks)
    except RuntimeError as exc:
        mark_task_fail(record_id, str(exc))
        return
    mark_done(record_id, saved)


def _backup(record_id, data, mime_type, qiniu_key):
    try:
        from app import upload_to_qiniu

        url = upload_to_qiniu(data, qiniu_key, mime_type)
        update_qiniu(record_id, qiniu_key, url)
    except Exception:
        log.exception("qiniu backup failed id=%s", record_id)
