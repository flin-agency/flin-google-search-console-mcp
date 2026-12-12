from __future__ import annotations

from typing import Annotated, Any, Literal, Sequence

from googleapiclient.errors import HttpError
from pydantic import Field

try:
    from mcp.server.fastmcp import FastMCP
    from mcp.server.fastmcp.exceptions import ToolError
    from mcp.types import ToolAnnotations
except ImportError:
    class ToolAnnotations(dict):  # type: ignore[no-redef]
        pass

    class ToolError(RuntimeError):
        pass

    class FastMCP:  # type: ignore[override]
        def __init__(self, name: str, instructions: str) -> None:
            self.name = name
            self.instructions = instructions

        def tool(self, **kwargs):
            def decorator(func):
                return func

            return decorator

        def run(self) -> None:
            raise RuntimeError(
                "mcp dependency is not installed. Install project dependencies first."
            )

from .auth import AuthenticationError, AuthenticationRequiredError, describe_auth_state
from . import __version__
from .config import ConfigurationError, load_settings, missing_required_env_vars
from .google_login import login_status, start_login
from .search_console import (
    PerformanceScope,
    UnsupportedAIReport,
    get_dimension_breakdown as get_dimension_breakdown_data,
    get_site as get_site_data,
    get_site_summary as get_site_summary_data,
    get_top_pages as get_top_pages_data,
    get_top_queries as get_top_queries_data,
    inspect_url as inspect_url_data,
    list_sites as list_sites_data,
    query_performance as query_performance_data,
)


PropertyId = Annotated[str | None, Field(
    description="Exact site_url from list_sites, including the sc-creator-profile: ID for a platform "
                "account. Omit to use the configured default. Get the ID from Google even when you know the handle.",
    examples=["sc-domain:example.com", "sc-creator-profile:tiktok.com/user/xyz"],
)]
SearchType = Annotated[str, Field(
    description="Use web for text search, webMultimodal for image-based searches such as Google Lens, "
                "or discover for Discover. Overall performance also supports image, video, news "
                "(Search News tab) and googleNews (Google News app and website).",
    examples=["web", "webMultimodal", "discover"],
)]
ReportFilters = Annotated[list[dict[str, str]] | None, Field(
    description="Filters are combined with AND. Each needs a dimension and expression. The default "
                "operator is equals. For generativeAi, filter by page or country, and by device on web "
                "or webMultimodal. Use start_date and end_date for the time range.",
    examples=[[{"dimension": "country", "operator": "equals", "expression": "CHE"}]],
)]
AI_DIMENSIONS = (
    "For generativeAi use page, country, date, hour (with data_state='hourly_all'), "
    "or device for web and webMultimodal. Individual query and searchAppearance breakdowns "
    "are available only in supported overall reports."
)
ReportScope = Annotated[PerformanceScope | None, Field(
    description="Use generativeAi for clicks, impressions and CTR from AI Overviews and AI Mode "
                "combined in Search, or AI features in Discover. The default overall already includes "
                "this traffic. Individual queries and average position are unavailable for generativeAi.",
    examples=["generativeAi", "overall"],
)]


mcp = FastMCP(
    name="flin-google-search-console-mcp",
    instructions=(
        "Read-only MCP server for Google Search Console performance analysis and URL inspection. "
        "For OAuth call start_google_login and show the returned URL to the user. Never open it automatically. "
        "Use list_sites to discover websites and platform properties (YouTube, Instagram, TikTok, X). "
        "Use get_site for the platform and optional handle. Pass the exact returned site_url to performance tools. "
        "For AI Overviews and AI Mode combined, or AI in Discover, use scope='generativeAi' with search_type "
        "web, webMultimodal or discover. This returns clicks, impressions and CTR. Overall already includes AI. "
        "AI history starts 2026-05-18. Platform history starts at verification. "
        "Daily BigQuery bulk export is configured separately in Search Console settings."
    ),
)


def _tool_error(exc: Exception) -> ToolError:
    """Expose only fixed messages; upstream exceptions can contain credentials or URLs."""
    if isinstance(exc, ConfigurationError):
        message = (
            "invalid_configuration: Check the Google OAuth configuration and account name. "
            "Named accounts must not refer to the default token file; omit account to use it."
        )
    elif isinstance(exc, AuthenticationRequiredError):
        message = "oauth_required: Use start_google_login and choose the intended Google account."
    elif isinstance(exc, AuthenticationError):
        message = (
            "authentication_failed: Check the saved credentials and token storage. "
            "Use a directory owned by you that other users cannot write to."
        )
    elif isinstance(exc, HttpError):
        status = exc.resp.status
        if status == 401:
            message = "oauth_required: Google rejected the credentials. Use start_google_login."
        elif status == 403:
            message = (
                "permission_denied: Google denied the request. "
                "Check property access, API enablement, and quota."
            )
        elif status == 429:
            message = "quota_exceeded: Google limited the requests. Try again later."
        elif status >= 500:
            message = "service_unavailable: Google is temporarily unavailable. Try again later."
        else:
            message = "google_request_failed: Google rejected the request. Check the tool arguments."
    elif isinstance(exc, TimeoutError):
        message = "request_timeout: The request timed out. Try again."
    elif isinstance(exc, OSError):
        message = "io_error: Check token storage permissions and network connectivity."
    elif isinstance(exc, UnsupportedAIReport):
        message = f"invalid_arguments: {exc}"
    elif isinstance(exc, ValueError):
        message = (
            "invalid_arguments: Check the dates, property, search type, scope, dimensions, filters, "
            "and pagination values."
        )
    else:
        message = "internal_error: The request failed. Restart the server and try again."
    return ToolError(message)


def _account_payload(account: str | None) -> dict[str, str]:
    if account is None:
        return {}

    normalized = account.strip()
    if not normalized:
        return {}

    return {"account": normalized}


def _read_only_tool(title: str, *, external: bool = True):
    return mcp.tool(annotations=ToolAnnotations(
        title=title,
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=external,
    ))


@mcp.tool(annotations=ToolAnnotations(
    title="Get a Google sign-in link",
    readOnlyHint=False,
    destructiveHint=False,
    idempotentHint=False,
    openWorldHint=True,
))
def start_google_login(account: str | None = None) -> dict[str, Any]:
    """Return a manual Google account-selection URL. Never opens the browser.

    Show the unchanged URL to the user and ask them to open it in their chosen
    browser profile on this same computer. Keep this MCP process running.
    Reauthorization replaces the OAuth token for the selected local account label.
    """
    try:
        return start_login(load_settings(), account)
    except Exception as exc:
        raise _tool_error(exc) from None


@_read_only_tool("Check Google sign-in progress", external=False)
def google_login_status(login_id: str) -> dict[str, str]:
    """Check the requested login without exposing its URL, code or credentials."""
    return login_status(login_id)


@_read_only_tool("Check Search Console connection", external=False)
def connection_status(account: str | None = None) -> dict[str, str]:
    """Report local setup and running version; never sign in, refresh tokens or call Google.

    A saved token cannot prove that Google still accepts it: auth_status is unknown
    in that case, and live_access remains not_checked. Run list_sites explicitly
    after signing in to check access; it may display private property names.
    """
    result = {
        "server_version": __version__,
        "configuration_status": "incomplete",
        "auth_status": "unknown",
        "live_access": "not_checked",
        "next_step": "Enter the Google Desktop OAuth client ID and secret in extension settings.",
    }
    if missing_required_env_vars():
        return result
    try:
        settings = load_settings()
        result["configuration_status"] = "configured"
        state = describe_auth_state(settings=settings, account=account)
    except ConfigurationError:
        result["configuration_status"] = "incomplete"
        result["next_step"] = "Check OAuth settings and the selected account label."
        return result
    except Exception:
        result["next_step"] = "Check private token storage permissions, then run connection_status again."
        return result
    if state["status"] in {"ready", "refreshable"}:
        result["next_step"] = "Run list_sites to check Google access; saved credentials have not been verified online."
    elif state["status"] == "oauth_required":
        result["auth_status"] = "unauthenticated"
        result["next_step"] = "Call start_google_login and open the link on this computer."
    else:
        result["next_step"] = "Check or remove the invalid local token after stopping the server, then call start_google_login."
    return result


@_read_only_tool("Check legacy Search Console health", external=False)
def health_check(account: str | None = None) -> dict[str, Any]:
    """Check local configuration and saved sign-in status without opening a browser or calling Google."""
    missing = missing_required_env_vars()
    if missing:
        return {
            "ok": False,
            "server_version": __version__,
            "status": "missing_configuration",
            "missing_env_vars": missing,
        }

    try:
        settings = load_settings()
        auth_state = describe_auth_state(settings=settings, account=account)
    except Exception as exc:
        raise _tool_error(exc) from None

    return {
        "ok": auth_state["status"] in {"ready", "refreshable"},
        "server_version": __version__,
        **_account_payload(account),
        "status": auth_state["status"],
        "default_site_url": settings.default_site_url,
        "has_token_file": auth_state["has_token_file"],
        "oauth_port": settings.oauth_port,
    }


@_read_only_tool("List website and platform properties")
def list_sites(account: str | None = None) -> dict[str, Any]:
    """Find accessible websites and YouTube, Instagram, TikTok or X properties (Google sites.list).

    Each item includes site_url and permission_level. Platform entries can include
    platform_property.platform and an optional handle. Use the exact sc-creator-profile:
    site_url in get_site and performance tools to measure visibility on Google.
    Opens Google sign-in in the browser if needed and saves or refreshes the local token.
    """
    try:
        result = list_sites_data(account=account)
        return {"ok": True, **result}
    except Exception as exc:
        raise _tool_error(exc) from None


@_read_only_tool("Get website or platform property details")
def get_site(site_url: PropertyId = None, account: str | None = None) -> dict[str, Any]:
    """Look up one property and its permission level with Google sites.get.

    For a sc-creator-profile: ID from list_sites, the result can also contain
    platform_property.platform (YouTube, Instagram, TikTok or X) and the optional handle.
    Pass the returned site_url to get_site_summary for Google Search, Discover or News metrics.
    Platform performance history begins when the property was verified in Search Console.
    """
    try:
        return {"ok": True, **get_site_data(site_url=site_url, account=account)}
    except Exception as exc:
        raise _tool_error(exc) from None


@_read_only_tool("Summarise Search Console performance")
def get_site_summary(
    start_date: str,
    end_date: str,
    site_url: PropertyId = None,
    search_type: SearchType = "web",
    data_state: str | None = None,
    account: str | None = None,
    scope: ReportScope = None,
) -> dict[str, Any]:
    """Get website or platform totals. The default overall scope includes generative AI.

    Set scope='generativeAi' for clicks, impressions and CTR from web, webMultimodal or
    discover. AI history begins 2026-05-18 or the platform verification date, whichever
    is later. An empty AI report has metrics=null. For the AI share of impressions, divide
    the AI total by the overall total for the same property, dates and search type.
    """
    try:
        result = get_site_summary_data(
            site_url=site_url,
            start_date=start_date,
            end_date=end_date,
            search_type=search_type,
            scope=scope,
            data_state=data_state,
            account=account,
        )
        return {"ok": True, **result}
    except Exception as exc:
        raise _tool_error(exc) from None


@_read_only_tool("Query Search Console performance")
def query_performance(
    start_date: str,
    end_date: str,
    site_url: PropertyId = None,
    dimensions: Annotated[Sequence[str] | None, Field(description=AI_DIMENSIONS, examples=[["page", "country"]])] = None,
    search_type: SearchType = "web",
    aggregation_type: str | None = None,
    data_state: str | None = None,
    row_limit: int = 1000,
    start_row: int = 0,
    filters: ReportFilters = None,
    account: str | None = None,
    scope: ReportScope = None,
) -> dict[str, Any]:
    """Query Search Analytics for one website or platform property with dimensions, filters and pagination.

    Use scope='generativeAi' for clicks, impressions and CTR in web, webMultimodal or
    discover. Group by page, country, date or hour (data_state='hourly_all').
    Page and country filters are supported. Both web types also support device.
    Google reports AI Overviews and AI Mode together.
    """
    try:
        result = query_performance_data(
            site_url=site_url,
            start_date=start_date,
            end_date=end_date,
            dimensions=dimensions,
            search_type=search_type,
            scope=scope,
            aggregation_type=aggregation_type,
            data_state=data_state,
            row_limit=row_limit,
            start_row=start_row,
            filters=filters,
            account=account,
        )
        return {"ok": True, **result}
    except Exception as exc:
        raise _tool_error(exc) from None


@_read_only_tool("Find top search queries")
def get_top_queries(
    start_date: str,
    end_date: str,
    site_url: PropertyId = None,
    search_type: SearchType = "web",
    data_state: str | None = None,
    row_limit: int = 1000,
    start_row: int = 0,
    filters: ReportFilters = None,
    account: str | None = None,
    scope: Literal["overall"] | None = None,
) -> dict[str, Any]:
    """Get top individual search queries for overall performance. For AI data use get_top_pages."""
    try:
        result = get_top_queries_data(
            site_url=site_url,
            start_date=start_date,
            end_date=end_date,
            search_type=search_type,
            scope=scope,
            data_state=data_state,
            row_limit=row_limit,
            start_row=start_row,
            filters=filters,
            account=account,
        )
        return {"ok": True, **result}
    except Exception as exc:
        raise _tool_error(exc) from None


@_read_only_tool("Find top pages")
def get_top_pages(
    start_date: str,
    end_date: str,
    site_url: PropertyId = None,
    search_type: SearchType = "web",
    data_state: str | None = None,
    row_limit: int = 1000,
    start_row: int = 0,
    filters: ReportFilters = None,
    account: str | None = None,
    scope: ReportScope = None,
) -> dict[str, Any]:
    """Rank website pages or platform content URLs by Google clicks.

    Use scope='generativeAi' for clicks, impressions and CTR in AI search features or Discover.
    """
    try:
        result = get_top_pages_data(
            site_url=site_url,
            start_date=start_date,
            end_date=end_date,
            search_type=search_type,
            scope=scope,
            data_state=data_state,
            row_limit=row_limit,
            start_row=start_row,
            filters=filters,
            account=account,
        )
        return {"ok": True, **result}
    except Exception as exc:
        raise _tool_error(exc) from None


@_read_only_tool("Break down Search Console performance")
def get_dimension_breakdown(
    start_date: str,
    end_date: str,
    dimension: Annotated[str, Field(description=AI_DIMENSIONS, examples=["country"])],
    site_url: PropertyId = None,
    search_type: SearchType = "web",
    data_state: str | None = None,
    row_limit: int = 1000,
    start_row: int = 0,
    filters: ReportFilters = None,
    account: str | None = None,
    scope: ReportScope = None,
) -> dict[str, Any]:
    """Break down website or platform performance. With scope='generativeAi', use page, country,
    date, hour (data_state='hourly_all'), or device for web and webMultimodal.
    """
    try:
        result = get_dimension_breakdown_data(
            dimension=dimension,
            site_url=site_url,
            start_date=start_date,
            end_date=end_date,
            search_type=search_type,
            scope=scope,
            data_state=data_state,
            row_limit=row_limit,
            start_row=start_row,
            filters=filters,
            account=account,
        )
        return {"ok": True, **result}
    except Exception as exc:
        raise _tool_error(exc) from None


@_read_only_tool("Inspect URL indexing status")
def inspect_url(
    inspection_url: str,
    site_url: str | None = None,
    language_code: str | None = None,
    account: str | None = None,
) -> dict[str, Any]:
    """Read Google's indexed status for a URL within an accessible property; does not request indexing."""
    try:
        result = inspect_url_data(
            site_url=site_url,
            inspection_url=inspection_url,
            language_code=language_code,
            account=account,
        )
        return {"ok": True, **result}
    except Exception as exc:
        raise _tool_error(exc) from None


def main() -> None:
    mcp.run()
