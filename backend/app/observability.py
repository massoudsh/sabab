"""تله‌متری اختیاری: اگر بسته‌های OpenTelemetry نصب و endpoint تنظیم باشد،
درخواست‌های HTTP ردیابی می‌شوند. در غیر این صورت فقط لاگ ساخت‌یافته فعال است.
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)


def setup_tracing(app) -> bool:
    endpoint = os.environ.get("CHERA_OTEL_ENDPOINT", "").strip()
    if not endpoint:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        log.warning("CHERA_OTEL_ENDPOINT set but opentelemetry packages are missing")
        return False
    provider = TracerProvider(resource=Resource.create({"service.name": "chera"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    FastAPIInstrumentor.instrument_app(app)
    return True
