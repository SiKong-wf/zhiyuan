import json
import logging
import threading
import time
import pika

from app.core.config import settings
from app.core.tracing import TRACE_HEADER_NAME, sanitize_or_generate_trace_id, trace_id_var
from app.rag.ingest import (
    delivery,
    record_delivery_failure,
    delete_lesson_chunks,
    delete_user_note_chunks,
    import_book,
    sync_lesson,
    sync_user_note,
)

logger = logging.getLogger(__name__)


class RagMqConsumer:
    """
    Background RabbitMQ consumer with explicit Dead-Letter Exchange (DLX) topology.
    Handles:
      - course.doc.updated / course.doc.deleted
      - user.note.updated / user.note.deleted
    """

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, name="rag-mq-consumer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                credentials = pika.PlainCredentials(settings.rabbit_user, settings.rabbit_password)
                params = pika.ConnectionParameters(
                    host=settings.rabbit_host,
                    port=settings.rabbit_port,
                    credentials=credentials,
                    heartbeat=30,
                )
                conn = pika.BlockingConnection(params)
                ch = conn.channel()

                # Declare DLX + DLQ
                ch.exchange_declare(exchange=settings.rabbit_dlx, exchange_type="topic", durable=True)
                ch.queue_declare(queue=settings.rabbit_dlq, durable=True)
                ch.queue_bind(queue=settings.rabbit_dlq, exchange=settings.rabbit_dlx, routing_key="rag.sync.dlq")

                # Declare Main Exchange + v2 Queue with DLX argument
                ch.exchange_declare(exchange=settings.rabbit_exchange, exchange_type="topic", durable=True)
                ch.queue_declare(
                    queue=settings.rabbit_queue,
                    durable=True,
                    arguments={
                        "x-dead-letter-exchange": settings.rabbit_dlx,
                        "x-dead-letter-routing-key": "rag.sync.dlq",
                    },
                )
                for rk in (
                    "course.doc.updated",
                    "course.doc.deleted",
                    "course.book.import",
                    "user.note.updated",
                    "user.note.deleted",
                ):
                    ch.queue_bind(queue=settings.rabbit_queue, exchange=settings.rabbit_exchange, routing_key=rk)

                ch.basic_qos(prefetch_count=1)
                logger.info("RabbitMQ v2 DLX consumer connected to queue=%s", settings.rabbit_queue)

                def callback(channel, method, properties, body):
                    payload = {}
                    trace_token = None
                    try:
                        payload = json.loads(body.decode("utf-8"))
                        headers = getattr(properties, "headers", None) or {}
                        raw_trace = headers.get(TRACE_HEADER_NAME) or payload.get("traceId")
                        if isinstance(raw_trace, bytes):
                            raw_trace = raw_trace.decode("utf-8", errors="ignore")
                        trace_token = trace_id_var.set(sanitize_or_generate_trace_id(raw_trace))

                        event_name = payload.get("event", method.routing_key)
                        msg_id = payload.get("msgId")

                        if not msg_id and payload.get("jobId"):
                            msg_id = f"legacy:{event_name}:{payload['jobId']}"
                        if not msg_id:
                            raise ValueError("Missing message id")
                        with delivery(msg_id, event_name) as claimed:
                            if not claimed:
                                res = {"status": "duplicate"}
                            else:
                                if event_name == "course.doc.deleted":
                                    res = delete_lesson_chunks(int(payload["lessonId"]))
                                elif event_name == "course.book.import":
                                    res = import_book(
                                        course_id=int(payload["courseId"]),
                                        job_id=int(payload["jobId"]),
                                        file_path=str(payload["filePath"]),
                                        import_mode=str(payload.get("importMode", "APPEND")),
                                        free_first_lesson=bool(payload.get("freeFirstLesson", True)),
                                    )
                                elif event_name == "course.doc.updated":
                                    res = sync_lesson(
                                        lesson_id=int(payload["lessonId"]),
                                        force=bool(payload.get("force", False)),
                                        job_id=int(payload["jobId"]) if payload.get("jobId") else None,
                                        parent_job_id=int(payload["parentJobId"]) if payload.get("parentJobId") else None,
                                    )
                                elif event_name == "user.note.updated":
                                    res = sync_user_note(int(payload["noteId"]))
                                elif event_name == "user.note.deleted":
                                    res = delete_user_note_chunks(int(payload["noteId"]))
                                else:
                                    raise ValueError("Unknown event")

                        logger.info("MQ handled %s -> %s", event_name, res.get("status"))
                    except Exception as exc:
                        if isinstance(payload, dict):
                            record_delivery_failure(payload, exc)
                        logger.exception("MQ message failed, routing to DLQ: %s", exc)
                        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
                    else:
                        channel.basic_ack(delivery_tag=method.delivery_tag)
                    finally:
                        if trace_token is not None:
                            trace_id_var.reset(trace_token)

                ch.basic_consume(queue=settings.rabbit_queue, on_message_callback=callback)
                while not self._stop_event.is_set():
                    conn.process_data_events(time_limit=1)
                conn.close()
            except Exception as exc:
                logger.warning("RabbitMQ consumer disconnected (%s), retrying in 5s...", exc)
                time.sleep(5)
