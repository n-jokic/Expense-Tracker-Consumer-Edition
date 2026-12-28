"""Account and category settings for the desktop client (NJO-14).

Thin handlers over services/account_commands.py and
services/taxonomy_commands.py. Category changes need the ``revision`` of
the list as If-Match. A password change and the account deletion need the
current password instead.
"""

from __future__ import annotations

from typing import Annotated, Any, Callable, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from domain.errors import error_responses
from services import account_commands, taxonomy_commands
from .activity_mutations import MutationResponse
from .plan_actions import _IF_MATCH, _KEY, _READ_ERRORS, _WRITE_ERRORS, _response
from .sessions import SESSION_COOKIE, DesktopSessionStore

_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1,
                                         max_length=80)]
_Subcategories = Annotated[list[_Name], Field(max_length=100)]


class PasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(max_length=500)
    new_password: str = Field(max_length=500)


class DeleteAccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: Literal["DELETE"]
    current_password: str = Field(max_length=500)


class CategoryAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: _Name
    subcategories: _Subcategories = []


class CategoryEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=500)
    new_name: _Name
    subcategories: _Subcategories


class CategoryOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    names: list[str] = Field(max_length=1000)


class CategoryDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=500)
    move_to: str | None = Field(default=None, max_length=500)


class Category(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    subcategories: list[str]
    reserved: bool
    expense_count: int
    recurring_count: int
    budget_count: int
    purchase_count: int


class CategoriesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categories: list[Category]
    revision: str


def register_account_routes(
        api,
        current_user: Callable[..., dict[str, Any]],
        require_csrf: Callable[..., dict[str, Any]],
        sessions: DesktopSessionStore,
        end_session: Callable[[Request, Response], None],
) -> None:
    router = APIRouter(prefix="/api/web/v1", tags=["account"])

    @router.post("/account/password", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def change_password(body: PasswordInput, request: Request,
                        idempotency_key: str | None = _KEY,
                        user: dict[str, Any] = Depends(require_csrf)):
        response = _response(account_commands.change_password(
            int(user["user_id"]), body.current_password, body.new_password,
            idempotency_key=idempotency_key))
        # Also on a replay: the first response may have been lost before this.
        sessions.revoke_user(int(user["user_id"]),
                             keep=request.cookies.get(SESSION_COOKIE))
        return response

    @router.post("/account/delete", responses=error_responses(
        401, 403, 404, 405, 422, 500))
    def delete_account(body: DeleteAccountInput, request: Request,
                       response: Response,
                       user: dict[str, Any] = Depends(require_csrf)
                       ) -> dict[str, bool]:
        account_commands.delete_account(int(user["user_id"]), body.current_password)
        sessions.revoke_user(int(user["user_id"]))
        end_session(request, response)
        return {"authenticated": False}

    @router.get("/settings/categories", response_model=CategoriesResponse,
                responses=_READ_ERRORS)
    def categories(user: dict[str, Any] = Depends(current_user)):
        return taxonomy_commands.list_categories(int(user["user_id"]))

    @router.post("/settings/categories", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def add_category(body: CategoryAdd, if_match: str | None = _IF_MATCH,
                     idempotency_key: str | None = _KEY,
                     user: dict[str, Any] = Depends(require_csrf)):
        return _response(taxonomy_commands.add_category(
            int(user["user_id"]), body.name, body.subcategories,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.post("/settings/categories/edit", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def edit_category(body: CategoryEdit, if_match: str | None = _IF_MATCH,
                      idempotency_key: str | None = _KEY,
                      user: dict[str, Any] = Depends(require_csrf)):
        return _response(taxonomy_commands.edit_category(
            int(user["user_id"]), body.name, body.new_name, body.subcategories,
            if_match=if_match, idempotency_key=idempotency_key))

    @router.post("/settings/categories/reorder", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def reorder_categories(body: CategoryOrder, if_match: str | None = _IF_MATCH,
                           idempotency_key: str | None = _KEY,
                           user: dict[str, Any] = Depends(require_csrf)):
        return _response(taxonomy_commands.reorder_categories(
            int(user["user_id"]), body.names, if_match=if_match,
            idempotency_key=idempotency_key))

    @router.post("/settings/categories/delete", response_model=MutationResponse,
                 responses=_WRITE_ERRORS)
    def delete_category(body: CategoryDelete, if_match: str | None = _IF_MATCH,
                        idempotency_key: str | None = _KEY,
                        user: dict[str, Any] = Depends(require_csrf)):
        return _response(taxonomy_commands.delete_category(
            int(user["user_id"]), body.name, body.move_to, if_match=if_match,
            idempotency_key=idempotency_key))

    api.include_router(router)
