"""First read-only desktop contract slice for Expense Tracker 2.0."""

from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any, Callable
from urllib.parse import unquote

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Match
from starlette.staticfiles import StaticFiles

from db import User as DBUser
from db import effective_taxonomy, get_data_revision, get_household_by_member, get_session, get_settings
from domain.errors import (
    error_payload as _error,
    error_responses as _error_responses,
    http_error as _http_error,
    unexpected_error as _unexpected_error,
    validation_error as _validation_error,
)
from domain.money import get_rates

from .activity_email import register_activity_email_routes
from .activity_import import register_activity_import_routes
from .activity_receipts import register_activity_receipt_routes
from .contracts import (
    BootstrapResponse, HealthResponse, Household, MeResponse,
    LoginRequest, LoginResponse, RegisterRequest, RegisterResponse,
    SessionResponse, StartupExchangeRequest, User,
)
from .dependencies import get_current_user
from .sessions import SESSION_COOKIE as _SESSION_COOKIE
from .sessions import DesktopSessionStore

_BOOTSTRAP_KEYS = (
    "default_currency", "monthly_budget", "fun_money", "fun_categories",
    "travel_budget", "travel_categories", "salary_day", "bill_reminder_days",
    "agent_confirm_threshold_eur",
)
_ERROR_RESPONSES = _error_responses(401, 404, 405, 422, 500)


def _user_record(principal: dict[str, Any]) -> MeResponse:
    uid = principal["user_id"]
    record = principal.get("user") or {}
    user = {key: record[key] for key in User.model_fields if key in record}
    user["id"] = uid
    user = user if all(key in user for key in ("username", "email", "display_name")) else None
    if user is None:
        with get_session() as session:
            db_user = session.query(DBUser).filter(DBUser.id == uid).first()
            user = {
                "id": db_user.id, "username": db_user.username,
                "email": db_user.email, "display_name": db_user.display_name or db_user.username,
                "household_id": db_user.household_id,
            } if db_user else None
    if user is None:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "message": "User not found"})
    household = get_household_by_member(uid)
    hh = None
    if household:
        hh = Household(
            id=int(household["id"]), name=str(household["name"]),
            members=[{"id": int(member["id"]), "display_name": str(member["display_name"])}
                     for member in get_household_members(int(household["id"]))],
        )
    return MeResponse(**User(**{k: user[k] for k in User.model_fields}).model_dump(), household=hh)


def _setup_complete(user_id: int) -> bool:
    with get_session() as session:
        user = session.query(DBUser).filter(DBUser.id == user_id).first()
        return bool(user and user.onboarding_complete)


def get_household_members(household_id: int) -> list[dict[str, int | str]]:
    from db import get_household_members as read_members
    return [{"id": int(member["id"]), "display_name": str(member["display_name"])}
            for member in read_members(household_id)]


def _asset_error(message: str = "Not found") -> JSONResponse:
    """Static-mount 404s use the project envelope — never a bare text body."""
    return JSONResponse(status_code=404, content=_error("ASSET_NOT_FOUND", message))


_BOOTSTRAP_COOKIE = "expense_tracker_bootstrap"


def _default_assets_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "desktop_ui" / "dist"
    return Path(__file__).resolve().parents[2] / "desktop_ui" / "dist"


class _SPAStaticFiles(StaticFiles):
    """Serve built assets and route browser paths to the built index safely."""

    def __init__(self, directory: Path):
        super().__init__(directory=str(directory), html=False, check_dir=False)
        self._asset_root = directory.resolve()

    async def get_response(self, path: str, scope: dict[str, Any]) -> Response:
        root = self._asset_root
        index = root / "index.html"
        if not root.is_dir() or not index.is_file():
            return _asset_error("desktop UI assets are unavailable.")
        try:
            raw_path = scope.get("raw_path", b"")
            raw_path = raw_path.decode("latin-1") if isinstance(raw_path, bytes) else str(raw_path)
            paths = (path, scope["path"], raw_path)
            decoded = unquote(path)
            if any(part == ".." for candidate in paths
                   for part in unquote(candidate).replace("\\", "/").split("/")):
                return _asset_error()
            request_path = unquote(scope["path"]).lstrip("/")
            assets_path = request_path == "assets" or request_path.startswith("assets/")
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if (exc.status_code != 404 or Path(decoded).name.find(".") >= 0
                    or assets_path):
                return _asset_error()
            return FileResponse(index)
        except (OSError, ValueError):
            return _asset_error()
        if response.status_code == 404 and (
                Path(decoded).name.find(".") >= 0 or assets_path):
            return _asset_error()
        return FileResponse(index) if response.status_code == 404 else response


def create_app(auth_dependency: Callable[..., dict[str, Any]] = get_current_user,
               session_store: DesktopSessionStore | None = None,
               assets_root: str | Path | None = None) -> FastAPI:
    api = FastAPI(title="Expense Tracker Desktop API", version="1.0.0")
    sessions = session_store or DesktopSessionStore()
    api.add_exception_handler(RequestValidationError, _validation_error)
    api.add_exception_handler(HTTPException, _http_error)
    api.add_exception_handler(StarletteHTTPException, _http_error)
    api.add_exception_handler(Exception, _unexpected_error)

    def principal(user: dict[str, Any] | None = Depends(auth_dependency)) -> dict[str, Any] | None:
        if user is None:
            return None
        if not isinstance(user, dict):
            raise HTTPException(status_code=422, detail={"code": "INVALID_PRINCIPAL", "message": "Authentication principal is invalid"})
        nested = user.get("user")
        if "user" in user and not isinstance(nested, dict):
            raise HTTPException(status_code=422, detail={"code": "INVALID_PRINCIPAL", "message": "Authentication principal is invalid"})
        for record in (user, nested or {}):
            for key in ("username", "email", "display_name"):
                if key in record and not isinstance(record[key], str):
                    raise HTTPException(status_code=422, detail={"code": "INVALID_PRINCIPAL", "message": "Authentication principal is invalid"})
            if "household_id" in record and record["household_id"] is not None and (
                isinstance(record["household_id"], bool)
                or not isinstance(record["household_id"], int)
                or record["household_id"] <= 0
            ):
                raise HTTPException(status_code=422, detail={"code": "INVALID_PRINCIPAL", "message": "Authentication principal is invalid"})
            if "device_id" in record and (
                isinstance(record["device_id"], bool)
                or not isinstance(record["device_id"], int)
                or record["device_id"] <= 0
            ):
                raise HTTPException(status_code=422, detail={"code": "INVALID_PRINCIPAL", "message": "Authentication principal is invalid"})
        ids = tuple(
            record[key]
            for record in (user, nested or {})
            for key in ("id", "user_id")
            if key in record
        )
        if any(value is None or isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in ids):
            raise HTTPException(status_code=422, detail={"code": "INVALID_PRINCIPAL", "message": "Authentication principal is invalid"})
        if len(set(ids)) > 1:
            raise HTTPException(status_code=422, detail={"code": "CONFLICTING_PRINCIPAL_IDS", "message": "Authentication principal IDs conflict"})
        if not ids:
            raise HTTPException(status_code=422, detail={"code": "INVALID_PRINCIPAL", "message": "Authentication principal is invalid"})
        uid = ids[0]
        record = {key: user[key] for key in ("username", "email", "display_name", "household_id") if key in user}
        record.update({key: nested[key] for key in ("username", "email", "display_name", "household_id") if nested and key in nested})
        record.setdefault("household_id", None)
        principal_record = {"user_id": uid, "user": record}
        if "device_id" in user:
            principal_record["device_id"] = user["device_id"]
        return principal_record

    def current_user(user: dict[str, Any] | None = Depends(principal)) -> dict[str, Any]:
        if user is None:
            raise HTTPException(status_code=401, detail={"code": "UNAUTHENTICATED", "message": "Authentication required"})
        return user

    def web_principal(request: Request,
                      bearer: dict[str, Any] | None = Depends(principal)) -> dict[str, Any] | None:
        if bearer is not None or "authorization" in request.headers:
            return bearer
        record = sessions.get(request.cookies.get(_SESSION_COOKIE))
        return {"user_id": record.user_id} if record else None

    def web_current_user(user: dict[str, Any] | None = Depends(web_principal)) -> dict[str, Any]:
        if user is None:
            raise HTTPException(status_code=401, detail={"code": "UNAUTHENTICATED", "message": "Authentication required"})
        return user

    def require_csrf(request: Request,
                     user: dict[str, Any] = Depends(web_current_user)) -> dict[str, Any]:
        authorization = request.headers.get("Authorization")
        if authorization is not None:
            if not authorization.startswith("Bearer "):
                raise HTTPException(status_code=401, detail={
                    "code": "UNAUTHENTICATED", "message": "Authentication required",
                })
            if request.cookies.get(_SESSION_COOKIE):
                raise HTTPException(status_code=403, detail={
                    "code": "SESSION_REQUIRED",
                    "message": "Use either bearer authentication or the desktop session cookie",
                })
            return user
        if not sessions.valid_csrf(request.cookies.get(_SESSION_COOKIE),
                                   request.headers.get("X-CSRF-Token")):
            raise HTTPException(status_code=403,
                                detail={"code": "CSRF_INVALID", "message": "CSRF token is missing or invalid"})
        return user

    @api.get("/health", response_model=HealthResponse, responses=_ERROR_RESPONSES, tags=["system"])
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @api.api_route("/health", methods=["HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"], include_in_schema=False)
    def health_wrong_method() -> None:
        raise HTTPException(status_code=405,
                            detail={"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed"})

    def set_bootstrap_cookie(request: Request, response: Response,
                             bootstrap: str) -> None:
        response.set_cookie(_BOOTSTRAP_COOKIE, bootstrap, max_age=300,
                            httponly=True, samesite="strict",
                            secure=request.url.scheme == "https",
                            path="/api/web/v1/session")

    def end_session(request: Request, response: Response) -> None:
        """Sign out, and let this browser sign in again without a restart. A
        bearer client had no desktop session, so it gets no such cookie."""
        token = request.cookies.get(_SESSION_COOKIE)
        sessions.revoke(token)
        response.delete_cookie(_SESSION_COOKIE, path="/")
        if token:
            set_bootstrap_cookie(request, response,
                                 sessions.exchange(sessions.startup_secret))

    @api.post("/api/web/v1/session/exchange", responses=_ERROR_RESPONSES,
              tags=["session"])
    def exchange(request: Request, response: Response,
                 body: StartupExchangeRequest) -> dict[str, bool]:
        bootstrap = sessions.exchange(body.secret)
        if bootstrap is None:
            raise HTTPException(status_code=401,
                                detail={"code": "STARTUP_SECRET_INVALID", "message": "Desktop startup authorization failed"})
        set_bootstrap_cookie(request, response, bootstrap)
        return {"ready": True}

    def require_startup(request: Request) -> None:
        """The guard of the routes that work without a session."""
        origin = request.headers.get("Origin")
        expected_origin = f"{request.url.scheme}://{request.url.netloc}"
        if origin in (None, "null") or origin != expected_origin:
            raise HTTPException(status_code=403, detail={
                "code": "ORIGIN_INVALID", "message": "A same-origin request is required",
            })
        if not sessions.get_bootstrap(request.cookies.get(_BOOTSTRAP_COOKIE)):
            raise HTTPException(status_code=401,
                                detail={"code": "BOOTSTRAP_REQUIRED", "message": "Desktop startup authorization is required"})

    @api.post("/api/web/v1/session/register", response_model=RegisterResponse,
              responses=_error_responses(400, 401, 403, 404, 405, 409, 422, 429, 500),
              tags=["session"], dependencies=[Depends(require_startup)])
    def register(body: RegisterRequest, idempotency_key: str | None = Header(
            default=None, alias="Idempotency-Key")) -> RegisterResponse:
        from services import account_commands
        account_commands.register(
            body.username, body.email, body.password, body.display_name,
            idempotency_key=idempotency_key)
        return RegisterResponse(created=True)

    @api.post("/api/web/v1/session/login", response_model=LoginResponse,
              responses=_ERROR_RESPONSES, tags=["session"],
              dependencies=[Depends(require_startup)])
    def login(request: Request, response: Response,
              body: LoginRequest) -> LoginResponse:
        from auth import login_user
        ok, user, _message = login_user(body.username, body.password)
        if not ok or user is None:
            raise HTTPException(status_code=401,
                                detail={"code": "INVALID_CREDENTIALS", "message": "Incorrect username or password"})
        if not sessions.consume_bootstrap_after_auth(request.cookies.get(_BOOTSTRAP_COOKIE)):
            raise HTTPException(status_code=401,
                                detail={"code": "BOOTSTRAP_REQUIRED", "message": "Desktop startup authorization is required"})
        token, csrf_token = sessions.issue(int(user["id"]))
        response.set_cookie(_SESSION_COOKIE, token, httponly=True,
                            samesite="strict", secure=request.url.scheme == "https",
                            max_age=sessions.session_ttl_seconds, path="/")
        response.delete_cookie(_BOOTSTRAP_COOKIE, path="/api/web/v1/session")
        # Like the legacy app: old portfolio prices refresh at sign-in.
        from market_data import maybe_refresh_in_background
        maybe_refresh_in_background(int(user["id"]))
        return LoginResponse(user=_user_record({"user_id": int(user["id"]), "user": user}),
                             csrf_token=csrf_token,
                             setup_complete=_setup_complete(int(user["id"])))

    @api.delete("/api/web/v1/session", responses=_ERROR_RESPONSES, tags=["session"])
    def logout(request: Request, response: Response,
               user: dict[str, Any] = Depends(require_csrf)) -> dict[str, bool]:
        end_session(request, response)
        return {"authenticated": False}

    @api.get("/api/web/v1/session", response_model=SessionResponse,
             responses=_ERROR_RESPONSES, tags=["session"])
    def session(request: Request, response: Response,
                user: dict[str, Any] | None = Depends(web_principal)) -> SessionResponse:
        response.headers["Cache-Control"] = "no-store"
        record = sessions.get(request.cookies.get(_SESSION_COOKIE))
        cookie_session = record is not None and "authorization" not in request.headers
        from auth import _registration_enabled
        return SessionResponse(authenticated=bool(user), user=_user_record(user) if user else None,
                               csrf_token=record.csrf_token if cookie_session else None,
                               setup_complete=_setup_complete(user["user_id"]) if user else None,
                               registration_enabled=_registration_enabled())

    @api.get("/api/web/v1/me", response_model=MeResponse, responses=_ERROR_RESPONSES, tags=["session"])
    def me(user: dict[str, Any] = Depends(web_current_user)) -> MeResponse:
        return _user_record(user)

    @api.get("/api/web/v1/bootstrap", response_model=BootstrapResponse, responses=_ERROR_RESPONSES, tags=["bootstrap"])
    def bootstrap(response: Response,
                  user: dict[str, Any] = Depends(web_current_user)) -> BootstrapResponse:
        response.headers["Cache-Control"] = "no-store"
        uid = user["user_id"]
        settings = get_settings(uid)
        categories, subcategories = effective_taxonomy(uid)
        safe_settings = {key: settings.get(key) for key in _BOOTSTRAP_KEYS}
        return BootstrapResponse(
            user_id=uid,
            revision=get_data_revision(uid),
            settings=safe_settings,
            rates=get_rates(settings),
            taxonomy={"categories": categories, "subcategories": subcategories},
            server_time=datetime.now(timezone.utc),
        )

    from .dashboard_api import register_dashboard_routes
    register_dashboard_routes(api, web_current_user, require_csrf)
    from .dashboard_data import register_dashboard_data_routes
    register_dashboard_data_routes(api, web_current_user, require_csrf)
    from .dashboard_drafts import register_dashboard_draft_routes
    register_dashboard_draft_routes(api, require_csrf)
    from .home_activity import register_home_activity_routes
    register_home_activity_routes(api, web_current_user)
    from .home_overview import register_home_overview_routes
    register_home_overview_routes(api, web_current_user, require_csrf)
    from .travel import register_travel_routes
    register_travel_routes(api, web_current_user, require_csrf)
    from .travel_overview import register_travel_overview_routes
    register_travel_overview_routes(api, web_current_user, require_csrf)
    from .activity_mutations import register_activity_mutation_routes
    register_activity_mutation_routes(api, require_csrf)
    register_activity_email_routes(api, require_csrf)
    register_activity_import_routes(api, web_current_user, require_csrf)
    register_activity_receipt_routes(api, web_current_user, require_csrf)
    from .plan import register_plan_routes
    register_plan_routes(api, web_current_user, require_csrf)
    from .income import register_income_routes
    register_income_routes(api, web_current_user, require_csrf)
    from .plan_actions import register_plan_action_routes
    register_plan_action_routes(api, web_current_user, require_csrf)
    from .savings_edits import register_savings_edit_routes
    register_savings_edit_routes(api, web_current_user, require_csrf)
    from .insights import register_insights_routes
    register_insights_routes(api, web_current_user)
    from .wealth import register_wealth_routes
    register_wealth_routes(api, web_current_user)
    from .portfolio import register_portfolio_routes
    register_portfolio_routes(api, web_current_user, require_csrf)
    from .household import register_household_routes
    register_household_routes(api, web_current_user, require_csrf)
    from .settings import register_settings_routes
    register_settings_routes(api, web_current_user, require_csrf)
    from .data import register_data_routes
    register_data_routes(api, web_current_user, require_csrf)
    from .sync_admin import register_sync_admin_routes
    register_sync_admin_routes(api, web_current_user, require_csrf)
    from .account import register_account_routes
    register_account_routes(api, web_current_user, require_csrf, sessions,
                            end_session)
    from .setup import register_setup_routes
    register_setup_routes(api, web_current_user, require_csrf)
    from .ml import register_ml_routes
    register_ml_routes(api, web_current_user, require_csrf)
    from .ask import register_ask_routes
    register_ask_routes(api, web_current_user, require_csrf)
    from .audit_log import register_audit_log_routes
    register_audit_log_routes(api, web_current_user)
    from .rewards import register_rewards_routes
    register_rewards_routes(api, web_current_user, require_csrf)

    @api.api_route("/api/web/v1", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   include_in_schema=False)
    @api.api_route("/api/web/v1/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   include_in_schema=False)
    def unknown_web_route(request: Request) -> None:
        if any(route.matches(request.scope)[0] == Match.PARTIAL for route in api.routes):
            raise HTTPException(status_code=405,
                                detail={"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed"})
        if request.url.path in ("/api/web/v1", "/api/web/v1/") and request.method not in ("GET", "HEAD"):
            raise HTTPException(status_code=405,
                                detail={"code": "METHOD_NOT_ALLOWED", "message": "Method not allowed"})
        raise HTTPException(status_code=404,
                            detail={"code": "ROUTE_NOT_FOUND", "message": "Route not found"})

    api.mount("/", _SPAStaticFiles(Path(assets_root) if assets_root is not None else _default_assets_root()), name="desktop-ui")

    return api


app = create_app()
