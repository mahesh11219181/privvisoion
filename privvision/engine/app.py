from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import re
import secrets
import subprocess
import time
from collections import OrderedDict, defaultdict, deque
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError

from .analysis import AnalysisResult, DOMAnalysisResult, analyze, analyze_dom
from .config import config_dir as default_config_dir, data_dir, load_or_create_token
from .face import FaceBackend, load_face_backend
from .ocr import OCRService, get_default_ocr_service
from .schemas import (
    AnalysisRequest,
    AnalysisResponse,
    AnalysisSettings,
    AnalysisStats,
    DOMAnalysisRequest,
    DOMAnalysisResponse,
    SafeObservation,
)
from privvision import __version__

MAX_BODY_BYTES = 16 * 1024 * 1024
RATE_LIMIT = 120
RATE_WINDOW_SECONDS = 60
CACHE_SIZE = 64


def _read_settings(path: Path) -> AnalysisSettings:
    if not path.exists():
        return AnalysisSettings()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"Could not read settings file: {path}") from error
    return AnalysisSettings.model_validate(raw)


def _write_settings(path: Path, settings: AnalysisSettings) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(settings.model_dump(mode="json"), ensure_ascii=False),
        encoding="utf-8",
    )
    temporary.chmod(0o600)
    temporary.replace(path)


def _client_is_loopback(client: tuple | None) -> bool:
    if not client:
        return False
    try:
        return ipaddress.ip_address(client[0]).is_loopback
    except ValueError:
        return False


class RequestGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if not _client_is_loopback(scope.get("client")):
            response = JSONResponse({"detail": "Loopback clients only"}, status_code=403)
            await response(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        try:
            content_length = int(headers.get(b"content-length", b"0"))
        except ValueError:
            response = JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)
            await response(scope, receive, send)
            return
        if content_length > MAX_BODY_BYTES:
            response = JSONResponse({"detail": "Request body exceeds the size limit"}, status_code=413)
            await response(scope, receive, send)
            return

        chunks: list[bytes] = []
        total_size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            total_size += len(chunk)
            if total_size > MAX_BODY_BYTES:
                response = JSONResponse({"detail": "Request body exceeds the size limit"}, status_code=413)
                await response(scope, receive, send)
                return
            chunks.append(chunk)
            if not message.get("more_body", False):
                break

        body = b"".join(chunks)
        delivered = False

        async def receive_body():
            nonlocal delivered
            if delivered:
                return {"type": "http.disconnect"}
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, receive_body, send)


class LocalEngine:
    def __init__(self):
        self.cache: OrderedDict[str, AnalysisResult | DOMAnalysisResult] = OrderedDict()
        self.cache_lock = asyncio.Lock()
        self.request_times: dict[str, deque[float]] = defaultdict(deque)

    async def analyze(
        self,
        request: AnalysisRequest,
        secret: bytes,
        face_backend: FaceBackend | None,
        ocr_backend: OCRService,
    ) -> AnalysisResult:
        encoded_request = request.model_dump_json().encode("utf-8")
        key = hashlib.sha256(encoded_request).hexdigest()
        async with self.cache_lock:
            cached = self.cache.get(key)
            if cached is not None:
                self.cache.move_to_end(key)
                return AnalysisResult(
                    detections=cached.detections,
                    safe_text=cached.safe_text,
                    sanitized_png_base64=cached.sanitized_png_base64,
                    latency_ms={**cached.latency_ms, "total_ms": 0.0},
                    cache_hit=True,
                )
        result = await asyncio.to_thread(
            analyze,
            request,
            secret,
            face_backend,
            ocr_backend,
        )
        async with self.cache_lock:
            self.cache[key] = result
            self.cache.move_to_end(key)
            while len(self.cache) > CACHE_SIZE:
                self.cache.popitem(last=False)
        return result

    async def analyze_dom(self, request: DOMAnalysisRequest, secret: bytes) -> DOMAnalysisResult:
        encoded_request = request.model_dump_json().encode("utf-8")
        key = "dom:" + hashlib.sha256(encoded_request).hexdigest()
        async with self.cache_lock:
            cached = self.cache.get(key)
            if cached is not None:
                self.cache.move_to_end(key)
                return DOMAnalysisResult(
                    detections=cached.detections,
                    safe_text=cached.safe_text,
                    latency_ms={**cached.latency_ms, "total_ms": 0.0},
                    cache_hit=True,
                )
        result = await asyncio.to_thread(analyze_dom, request, secret)
        async with self.cache_lock:
            self.cache[key] = result
            self.cache.move_to_end(key)
            while len(self.cache) > CACHE_SIZE:
                self.cache.popitem(last=False)
        return result

    def allow_request(self, address: str, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        events = self.request_times[address]
        while events and current - events[0] >= RATE_WINDOW_SECONDS:
            events.popleft()
        if len(events) >= RATE_LIMIT:
            return False
        events.append(current)
        return True


def _response_stats(result: AnalysisResult) -> AnalysisStats:
    n_detections = len(result.detections)
    return AnalysisStats(
        latency_ms=result.latency_ms,
        n_detections=n_detections,
        privacy_score=100.0 if n_detections else 0.0,
        cache_hit=result.cache_hit,
    )


def create_app(
    *,
    config_dir: Path | None = None,
    extension_id: str | None = None,
    model_dir: Path | None = None,
) -> FastAPI:
    directory = (config_dir or default_config_dir()).expanduser()
    token = load_or_create_token(directory)
    settings_path = directory / "settings.json"
    engine = LocalEngine()
    try:
        current_settings = _read_settings(settings_path)
    except RuntimeError as error:
        raise RuntimeError(f"Unable to initialize the local engine: {error}") from error
    extension_identifier = extension_id or os.environ.get("PRIVVISION_EXTENSION_ID")
    extension_id_path = directory / "extension-id"
    if not extension_identifier and extension_id_path.exists():
        extension_identifier = extension_id_path.read_text(encoding="ascii").strip()
    if extension_identifier and not re.fullmatch(r"[a-p]{32}", extension_identifier):
        raise RuntimeError("The configured extension ID must be 32 characters from a-p")

    app = FastAPI(title="PrivVision Local Engine", version=__version__)
    origins = [f"chrome-extension://{extension_identifier}"] if extension_identifier else []
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
        max_age=600,
    )
    app.add_middleware(RequestGuard)
    app.state.config_dir = directory
    app.state.pairing_token = token
    app.state.engine = engine
    app.state.ocr_backend = get_default_ocr_service()
    app.state.ocr_ok = app.state.ocr_backend.available
    app.state.model_dir = model_dir or data_dir() / "models"
    try:
        app.state.face_backend = load_face_backend(app.state.model_dir)
        app.state.face_error = None
    except (ImportError, RuntimeError) as error:
        app.state.face_backend = None
        app.state.face_error = type(error).__name__

    async def authenticate(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> None:
        address = request.client.host if request.client else "unknown"
        if not engine.allow_request(address):
            raise HTTPException(status_code=429, detail="Rate limit exceeded")
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Bearer token required")
        supplied = authorization.removeprefix("Bearer ").strip()
        if not secrets.compare_digest(supplied, token):
            raise HTTPException(status_code=401, detail="Invalid bearer token")

    @app.get("/v1/health")
    async def health(_: None = Depends(authenticate)):
        return {
            "status": "ok",
            "version": __version__,
            "ocr_ok": app.state.ocr_ok,
            "face_backend": app.state.face_backend.name if app.state.face_backend else "unavailable",
            "face_status": (
                {"status": "ready", "backend": app.state.face_backend.name}
                if app.state.face_backend
                else {
                    "status": "unavailable",
                    "reason": (
                        f"YuNet initialization or inference failed ({app.state.face_error})"
                        if app.state.face_error
                        else "YuNet model is not installed"
                    ),
                }
            ),
            "models": {
                "ocr": (
                    app.state.ocr_backend.active_backend.name
                    if app.state.ocr_backend.active_backend
                    else None
                ),
                "ocr_fallback": (
                    app.state.ocr_backend.fallback_backend.name
                    if app.state.ocr_backend.fallback_backend
                    else None
                ),
                "face": (
                    {"status": "ready", "name": app.state.face_backend.name}
                    if app.state.face_backend
                    else {
                        "status": "unavailable",
                        "reason": (
                            f"YuNet initialization or inference failed ({app.state.face_error})"
                            if app.state.face_error
                            else "YuNet model is not installed"
                        ),
                    }
                ),
            },
        }

    async def perform_analysis(body: AnalysisRequest) -> AnalysisResult:
        try:
            return await engine.analyze(
                body,
                token.encode("ascii"),
                app.state.face_backend,
                app.state.ocr_backend,
            )
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except (RuntimeError, subprocess.TimeoutExpired) as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @app.post("/v1/analyze/dom", response_model=DOMAnalysisResponse)
    async def analyze_dom_route(body: DOMAnalysisRequest, _: None = Depends(authenticate)):
        result = await engine.analyze_dom(body, token.encode("ascii"))
        return DOMAnalysisResponse(
            detections=result.detections,
            safe_text=result.safe_text,
            stats=AnalysisStats(
                latency_ms=result.latency_ms,
                n_detections=len(result.detections),
                privacy_score=100.0 if result.detections else 0.0,
                cache_hit=result.cache_hit,
            ),
        )

    @app.post("/v1/analyze", response_model=AnalysisResponse)
    async def analyze_route(body: AnalysisRequest, _: None = Depends(authenticate)):
        result = await perform_analysis(body)
        return AnalysisResponse(
            detections=result.detections,
            safe_text=result.safe_text,
            sanitized_png_base64=result.sanitized_png_base64,
            stats=_response_stats(result),
        )

    @app.post("/v1/observe", response_model=SafeObservation)
    async def observe_route(body: AnalysisRequest, _: None = Depends(authenticate)):
        result = await perform_analysis(body)
        return SafeObservation(
            safe_text=result.safe_text,
            sanitized_png_base64=result.sanitized_png_base64,
            stats=_response_stats(result),
        )

    @app.get("/v1/settings")
    async def get_settings(_: None = Depends(authenticate)):
        return current_settings

    @app.put("/v1/settings")
    async def put_settings(body: AnalysisSettings, _: None = Depends(authenticate)):
        nonlocal current_settings
        _write_settings(settings_path, body)
        current_settings = body
        return current_settings

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError):
        return JSONResponse(
            {
                "detail": [
                    {"loc": item.get("loc", []), "msg": "Invalid request field", "type": item.get("type")}
                    for item in error.errors()
                ]
            },
            status_code=422,
        )

    return app


app = create_app()
