import json
import logging
import threading
import time
import pika

from app.core.config import settings
from app.rag.ingest import (
    delete_lesson_chunks,
    delete_user_note_chunks,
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
                    "user.note.updated",
                    "user.note.deleted",
                ):
                    ch.queue_bind(queue=settings.rabbit_queue, exchange=settings.rabbit_exchange, routing_key=rk)

                ch.basic_qos(prefetch_count=1)
                logger.info("RabbitMQ v2 DLX consumer connected to queue=%s", settings.rabbit_queue)

                def callback(channel, method, properties, body):
                    try:
                        payload = json.loads(body.decode("utf-8"))
                        event_name = payload.get("event", method.routing_key)

                        if event_name == "course.doc.deleted":
                            res = delete_lesson_chunks(int(payload["lessonId"]))
                        elif event_name == "course.doc.updated":
                            res = sync_lesson(
                                lesson_id=int(payload["lessonId"]),
                                force=bool(payload.get("force", False)),
                                job_id=int(payload["jobId"]) if payload.get("jobId") else None,
                                file_path=payload.get("filePath"),
                                source_format=payload.get("sourceFormat"),
                            )
                        elif event_name == "user.note.updated":
                            res = sync_user_note(int(payload["noteId"]))
                        elif event_name == "user.note.deleted":
                            res = delete_user_note_chunks(int(payload["noteId"]))
                        else:
                            res = {"status": "ignored"}

                        logger.info("MQ handled %s -> %s", event_name, res.get("status"))
                        channel.basic_ack(delivery_tag=method.delivery_tag)
                    except Exception as exc:
                        logger.exception("MQ message failed, routing to DLQ: %s", exc)
                        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

                ch.basic_consume(queue=settings.rabbit_queue, on_message_callback=callback)
                while not self._stop_event.is_set():
                    conn.process_data_events(time_limit=1)
                conn.close()
            except Exception as exc:
                logger.warning("RabbitMQ consumer disconnected (%s), retrying in 5s...", exc)
                time.sleep(5)
