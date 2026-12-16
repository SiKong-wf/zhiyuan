from contextvars import ContextVar
import logging
import re
import uuid

TRACE_HEADER_NAME = "X-Trace-Id"
_SAFE_TRACE_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

trace_id_var: ContextVar[str] = ContextVar("trace_id", default="none")


def sanitize_or_generate_trace_id(raw: str | None) -> str:
    if raw:
        cleaned = raw.strip()
        if _SAFE_TRACE_RE.match(cleaned):
            return cleaned
    return uuid.uuid4().hex[:16]


def get_current_trace_id() -> str:
    val = trace_id_var.get()
    return val if val and val != "none" else uuid.uuid4().hex[:16]


class TraceIdLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.trace_id = trace_id_var.get()
        return True


def configure_logging_with_trace_id() -> None:
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] [traceId=%(trace_id)s] %(name)s: %(message)s",
        )
    else:
        fmt = logging.Formatter(
            "%(asctime)s [%(levelname)s] [traceId=%(trace_id)s] %(name)s: %(message)s"
        )
        for h in root.handlers:
            h.setFormatter(fmt)

    trace_filter = TraceIdLogFilter()
    for h in root.handlers:
        if not any(isinstance(f, TraceIdLogFilter) for f in h.filters):
            h.addFilter(trace_filter)
