"""Bounded, sanitized request telemetry without buffering SSE or request bodies."""
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import perf_counter


log = logging.getLogger('choukai.requests')


def configure_request_logging(directory, max_bytes=5 * 1024 * 1024, backup_count=2):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    handler = RotatingFileHandler(directory / 'requests.jsonl', maxBytes=max_bytes,
                                  backupCount=backup_count, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(message)s'))
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    return handler


def stop_request_logging(handler):
    log.removeHandler(handler)
    handler.close()


class RequestTelemetry:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        started = perf_counter()
        status, streaming, recorded = 500, False, False

        def record(code):
            nonlocal recorded
            recorded = True
            log.info(json.dumps({'kind': 'request', 'at': datetime.now(timezone.utc).isoformat(),
                'route': getattr(scope.get('route'), 'path', 'unmatched'),
                'status': code, 'duration_ms': round((perf_counter() - started) * 1000, 3),
                'stream': streaming}, separators=(',', ':')))

        async def measured_send(message):
            nonlocal status, streaming
            if message['type'] == 'http.response.start':
                status = message['status']
                streaming = any(key.lower() == b'content-type' and value.startswith(b'text/event-stream')
                                for key, value in message.get('headers', []))
            await send(message)
            if streaming and message['type'] == 'http.response.start':
                record(status)
            elif not streaming and message['type'] == 'http.response.body' and not message.get('more_body', False):
                record(status)

        try:
            await self.app(scope, receive, measured_send)
        except Exception:
            record(500)
            raise
        finally:
            if not recorded:
                record(status)
