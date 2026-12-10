"""FastAPI route definitions for GET /health and POST /decide."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.api.schemas import error_response
from app.core.event_processor import process_event
from app.core.event_sequencer import EventSequencer
from app.core.exceptions import NightWatchError, ValidationError
from app.core.session_manager import SessionManager
from app.core.validator import validate_event_structure, validate_session_accounts
from app.engine.rule_compiler import compile_ruleset
from app.models.event import canonical_payload

logger = logging.getLogger("nightwatch")


def _reject_nonstandard_json(constant: str) -> Any:
    raise ValueError(f"Invalid JSON constant: {constant}")


def create_router() -> APIRouter:
    """Create a router backed by fresh isolated SessionManager and EventSequencer."""
    router = APIRouter()
    session_manager = SessionManager(compile_ruleset=compile_ruleset)
    sequencer = EventSequencer(process_event=process_event)

    @router.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @router.post(
        "/decide",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": {"type": "object"},
                    }
                },
            }
        },
    )
    async def decide(request: Request) -> JSONResponse:
        try:
            raw_bytes = await request.body()
            if not raw_bytes:
                raise ValidationError("MALFORMED_JSON", "Empty body")
            try:
                raw_text = raw_bytes.decode("utf-8")
                payload = json.loads(raw_text, parse_constant=_reject_nonstandard_json)
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                raise ValidationError("MALFORMED_JSON", "Invalid JSON") from exc

            if not isinstance(payload, dict):
                raise ValidationError("MALFORMED_JSON", "Body must be JSON object")

            validate_event_structure(payload)
            canon = canonical_payload(payload)

            if payload["type"] == "SESSION_START":
                status_code, body = await session_manager.start_session(payload, canon)
                return JSONResponse(status_code=status_code, content=body)

            session = await session_manager.get_session(payload["session_id"])
            validate_session_accounts(session, payload)
            status_code, body = await sequencer.submit(session, payload, canon)
            return JSONResponse(status_code=status_code, content=body)

        except NightWatchError as exc:
            return JSONResponse(
                status_code=exc.status_code,
                content=error_response(exc.error_code),
            )
        except Exception:
            logger.exception("Unhandled error in /decide")
            return JSONResponse(
                status_code=500,
                content={"error": "INTERNAL_ERROR"},
            )

    return router
