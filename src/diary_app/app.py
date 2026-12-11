"""FastAPI application factory for the diary backend."""

import datetime
import logging
import os
import pathlib
from collections.abc import Callable

import fastapi
import fastapi.responses
import fastapi.staticfiles
import httpx
from starlette.middleware import sessions
from starlette.responses import Response
from starlette.types import Scope

from diary_app import config, outlook, planner, security
from diary_app.web import calendar as calendar_web
from diary_app.web import meals, pages, recipe_pages, shopping
from diary_app.web import school as school_web
from diary_app.web import today as today_web

_logger = logging.getLogger(__name__)
_STATIC = pathlib.Path(__file__).parent / "web" / "static"
_REVALIDATE = (".css", ".js")


class _StaticFiles(fastapi.staticfiles.StaticFiles):
    """Static files whose stylesheet and script are re-checked on every load.

    The pages link ``/static/app.css`` without a version, and a browser may
    keep an old copy for hours when told nothing (a phone once drew a new
    page with the previous deploy's stylesheet). ``no-cache`` makes it ask
    first; the answer is a tiny 304 when nothing changed. Fonts never change,
    so they stay cached.
    """

    def file_response(
        self,
        full_path: os.PathLike[str] | str,
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        """Builds the response, adding the cache rule for CSS and JS."""
        response = super().file_response(
            full_path, stat_result, scope, status_code
        )
        if str(full_path).endswith(_REVALIDATE):
            response.headers["Cache-Control"] = "no-cache"
        return response


# The kitchen iPad should stay logged in, so the cookie lasts a year.
_SESSION_MAX_AGE_SECONDS = 365 * 24 * 60 * 60
_GRAPH_TIMEOUT_SECONDS = 20.0


# iOS asks for these paths when a page has no (usable) icon link, and sends
# no cookie for some of them, so they are public.
_ICON_GUESSES = (
    "apple-touch-icon.png",
    "apple-touch-icon-precomposed.png",
    "apple-touch-icon-152x152.png",
    "apple-touch-icon-152x152-precomposed.png",
    "apple-touch-icon-180x180.png",
    "apple-touch-icon-180x180-precomposed.png",
)


def _serve_icon_guesses(app: fastapi.FastAPI) -> None:
    def icon() -> fastapi.responses.FileResponse:
        return fastapi.responses.FileResponse(
            _STATIC / "apple-touch-icon.png", media_type="image/png"
        )

    for name in _ICON_GUESSES:
        app.add_api_route(f"/{name}", icon, include_in_schema=False)


def _graph_from(settings: config.Settings) -> outlook.GraphClient | None:
    if not settings.ms_client_id:
        return None
    return outlook.GraphClient(
        outlook.MsalTokenSource(
            settings.ms_client_id, settings.outlook_token_path
        ),
        httpx.Client(timeout=_GRAPH_TIMEOUT_SECONDS),
        timezone=settings.timezone,
    )


def create_app(
    settings: config.Settings | None = None,
    *,
    http_client: httpx.Client | None = None,
    resolve: Callable[[str], list[str]] | None = None,
    today: Callable[[], datetime.date] = datetime.date.today,
    graph: outlook.GraphClient | None = None,
) -> fastapi.FastAPI:
    """Builds the FastAPI application.

    Run it with ``uvicorn --factory diary_app.app:create_app``.

    Args:
        settings: Configuration to use. When omitted, settings are loaded
            from the environment.
        http_client: Client for recipe imports and the school website.
            Tests pass one with a mock transport; when omitted, a real client
            is made on first use.
        resolve: Turns a host name into IP addresses for the safety check
            on those fetches. Defaults to the system resolver.
        today: Returns today's date, for the shopping pages. Tests pass a
            fixed date; the default is the real one.
        graph: Microsoft Graph client for the calendar. Tests pass one wired
            to a fake; when omitted, a real one is made if ``MS_CLIENT_ID``
            is set, and otherwise the calendar pages say Outlook is not
            connected.

    Returns:
        A configured FastAPI application.

    Raises:
        pydantic.ValidationError: If ``settings`` is omitted and required
            environment variables are missing.
    """
    if settings is None:
        settings = config.Settings()

    logging.basicConfig(level=settings.log_level)
    # Log only that credentials exist: values must never reach the logs.
    _logger.info("Starting diary-app (credentials configured)")

    app = fastapi.FastAPI(title="diary-app")
    app.state.database_path = settings.database_path
    app.state.error_banner = settings.error_banner
    app.state.http_client = http_client
    app.state.resolve = resolve
    app.state.today = today
    app.state.timezone = settings.timezone
    app.state.graph = graph or _graph_from(settings)
    # The one place to swap in a different (e.g. AI-backed) suggester.
    app.state.suggester = planner.RuleBasedSuggester()
    app.state.pin_checker = security.PinChecker(
        settings.household_pin.get_secret_value()
    )
    # The home network is plain HTTP, so the cookie cannot be marked Secure;
    # SameSite=Lax keeps it off cross-site form posts.
    app.add_middleware(
        sessions.SessionMiddleware,
        secret_key=settings.session_secret.get_secret_value(),
        session_cookie="diary_session",
        max_age=_SESSION_MAX_AGE_SECONDS,
        same_site="lax",
        https_only=False,
    )
    app.mount(
        "/static",
        _StaticFiles(directory=_STATIC),
        name="static",
    )

    @app.exception_handler(security.NotLoggedInError)
    def redirect_to_login(
        _request: fastapi.Request, _exc: security.NotLoggedInError
    ) -> fastapi.responses.RedirectResponse:
        return fastapi.responses.RedirectResponse("/login", status_code=303)

    _serve_icon_guesses(app)
    app.include_router(pages.router)
    app.include_router(meals.router)
    app.include_router(recipe_pages.router)
    app.include_router(shopping.router)
    app.include_router(calendar_web.router)
    app.include_router(school_web.router)
    app.include_router(today_web.router)

    @app.get("/")
    def read_root() -> dict[str, str]:
        """Returns a greeting."""
        return {"message": "Hello from diary-app"}

    @app.get("/health")
    def read_health() -> dict[str, str]:
        """Returns liveness status for deploy checks."""
        return {"status": "ok"}

    @app.get("/config-check")
    def read_config_check() -> dict[str, bool]:
        """Reports whether credentials are loaded, never their value."""
        return {
            "household_pin_configured": bool(
                settings.household_pin.get_secret_value()
            ),
            "session_secret_configured": bool(
                settings.session_secret.get_secret_value()
            ),
        }

    return app
