"""Reach the owned llama.cpp child over loopback HTTP and validate what it answers."""

from __future__ import annotations

import http.client
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from agent_practice_docs.semantic import daemon_framing
from scripts.benchmarks.runtime.llama_responses import (
    DaemonRuntimeTrialError,
    is_json_object,
    is_object_list,
)

if TYPE_CHECKING:
    from scripts.benchmarks.runtime.llama_responses import JsonObject


_MAX_HTTP_RESPONSE_BYTES = 16 * 1024 * 1024


class LlamaHttpTransport(Protocol):
    """The narrow loopback HTTP boundary between the daemon and its owned child."""

    def ready(self, *, model_alias: str, timeout_sec: float) -> bool: ...

    def post(self, *, path: str, payload: JsonObject, timeout_sec: float) -> JsonObject: ...


@dataclass(frozen=True, slots=True)
class LoopbackLlamaTransport:
    """Bounded stdlib transport that can reach only the child owned by this provider."""

    port: int

    def ready(self, *, model_alias: str, timeout_sec: float) -> bool:
        if not self._health_is_ready(timeout_sec):
            return False
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout_sec)
        try:
            connection.request("GET", "/v1/models")
            response = connection.getresponse()
            response_bytes = response.read(_MAX_HTTP_RESPONSE_BYTES + 1)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return False
        finally:
            connection.close()
        if len(response_bytes) > _MAX_HTTP_RESPONSE_BYTES or not 200 <= response.status < 300:
            return False
        try:
            raw: object = json.loads(response_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
        return _response_has_model_alias(raw, model_alias)

    def _health_is_ready(self, timeout_sec: float) -> bool:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout_sec)
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            response.read(_MAX_HTTP_RESPONSE_BYTES + 1)
            return 200 <= response.status < 300
        except OSError:
            return False
        finally:
            connection.close()

    def post(self, *, path: str, payload: JsonObject, timeout_sec: float) -> JsonObject:
        request_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if len(request_bytes) > daemon_framing.MAX_REQUEST_BYTES:
            raise DaemonRuntimeTrialError("candidate HTTP request exceeds daemon frame bound")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout_sec)
        try:
            connection.request(
                "POST",
                path,
                body=request_bytes,
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            response_bytes = response.read(_MAX_HTTP_RESPONSE_BYTES + 1)
        finally:
            connection.close()
        if len(response_bytes) > _MAX_HTTP_RESPONSE_BYTES:
            raise DaemonRuntimeTrialError("candidate HTTP response exceeds bound")
        if not 200 <= response.status < 300:
            raise DaemonRuntimeTrialError(f"candidate HTTP status {response.status}")
        raw: object = json.loads(response_bytes.decode("utf-8"))
        if not is_json_object(raw):
            raise DaemonRuntimeTrialError("candidate HTTP response must be a JSON object")
        return raw


def _response_has_model_alias(value: object, model_alias: str) -> bool:
    if not is_json_object(value):
        return False
    raw_models = value.get("data")
    if not is_object_list(raw_models):
        return False
    for raw_model in raw_models:
        if is_json_object(raw_model) and raw_model.get("id") == model_alias:
            return True
    return False
