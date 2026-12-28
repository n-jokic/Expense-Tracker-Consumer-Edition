"""Order emails on the desktop Activity page (NJO-44).

These routes only read: they turn a pasted or fetched email into candidates.
The user books a candidate with the normal expense route. An email stays
unread until the page confirms it, so a lost reply loses nothing. To confirm
twice has no further effect, so that route needs no Idempotency-Key. The text
of an email is never stored or logged.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from domain.errors import error_responses
from services import mail_ingestion, mail_poller

_ERRORS = error_responses(401, 403, 404, 405, 422, 500)
_INBOX_ERRORS = error_responses(401, 403, 404, 405, 422, 500, 502)


class EmailText(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=100_000)


class EmailCandidate(BaseModel):
    """``amount`` has no currency: the parser does not read one."""

    model_config = ConfigDict(extra="forbid")

    description: str
    amount: float
    category: str
    subcategory: str
    date: date | None
    confidence: float
    source_email: str | None = None
    uid: str | None = None


class EmailCandidates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[EmailCandidate]


class FetchedCandidates(EmailCandidates):
    checked: int
    uids_without_candidates: list[str]


class SeenEmails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    uids: list[Annotated[str, StringConstraints(pattern=r"^[0-9]{1,10}$")]] = Field(
        min_length=1, max_length=50)


def _candidates(items: list[dict]) -> list[dict]:
    return [{"amount": item["amount_eur"],
             **{key: value for key, value in item.items() if key != "amount_eur"}}
            for item in items]


def _reject(exc: mail_poller.InboxError) -> HTTPException:
    return HTTPException(
        status_code=422 if exc.code == "INBOX_NOT_CONFIGURED" else 502,
        detail={"code": exc.code, "message": str(exc)})


def register_activity_email_routes(
        api, require_csrf: Callable[..., dict[str, Any]]) -> None:
    router = APIRouter(prefix="/api/web/v1/activity/email", tags=["activity"])

    @router.post("/parse", response_model=EmailCandidates, responses=_ERRORS)
    def parse(body: EmailText, user: dict[str, Any] = Depends(require_csrf)):
        return {"candidates": _candidates(
            mail_ingestion.parse_email_text(body.text))}

    @router.post("/fetch", response_model=FetchedCandidates,
                 responses=_INBOX_ERRORS)
    def fetch(user: dict[str, Any] = Depends(require_csrf)):
        try:
            result = mail_poller.fetch_candidates(int(user["user_id"]))
        except mail_poller.InboxError as exc:
            raise _reject(exc) from exc
        return {**result, "candidates": _candidates(result["candidates"])}

    @router.post("/seen", status_code=204, response_class=Response,
                 responses=_INBOX_ERRORS)
    def seen(body: SeenEmails, user: dict[str, Any] = Depends(require_csrf)):
        try:
            mail_poller.mark_emails_seen(int(user["user_id"]), body.uids)
        except mail_poller.InboxError as exc:
            raise _reject(exc) from exc

    api.include_router(router)
