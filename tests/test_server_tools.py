from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import quote, urlsplit
import asyncio
import json

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import HttpMockSequence
from httplib2 import Response
from mcp.shared.memory import create_connected_server_and_client_session
import pytest

from flin_google_search_console_mcp import search_console, server


def test_mcp_advertises_read_only_annotations() -> None:
    async def list_tools():
        async with create_connected_server_and_client_session(server.mcp) as client:
            response = await client.list_tools()
            assert len(response.tools) == 12
            for tool in response.tools:
                assert tool.annotations is not None
                assert tool.annotations.title
                assert tool.annotations.readOnlyHint is (tool.name != "start_google_login")
                assert tool.annotations.destructiveHint is False
                assert tool.annotations.idempotentHint is (tool.name != "start_google_login")
                assert tool.annotations.openWorldHint is (tool.name not in {"health_check", "connection_status", "google_login_status"})

    asyncio.run(list_tools())


@pytest.mark.parametrize(("tool", "search_type", "arguments", "dimensions"), [
    ("get_site_summary", "web", {}, []),
    ("get_top_pages", "discover", {}, ["page"]),
    ("get_dimension_breakdown", "webMultimodal", {"dimension": "device"}, ["device"]),
    ("get_dimension_breakdown", "web", {"dimension": "hour", "data_state": "hourly_all"}, ["hour"]),
    ("query_performance", "web", {"dimensions": ["date", "page"], "start_row": 10,
                                  "filters": [{"dimension": "country", "expression": "CHE"}]}, ["date", "page"]),
])
def test_ai_reports_from_mcp_client_to_google_http(monkeypatch, tool, search_type, arguments, dimensions):
    metrics = {"clicks": 3, "impressions": 40, "ctr": 0.075}
    keys = ["test-" + dimension for dimension in dimensions]
    response = {"rows": [{"keys": keys, **metrics}]}
    http = HttpMockSequence([({"status": "200"}, json.dumps(response))])
    service = build("searchconsole", "v1", http=http, static_discovery=True)
    monkeypatch.setattr(search_console, "get_search_console_service", lambda **kwargs: service)

    async def run_report():
        async with create_connected_server_and_client_session(server.mcp) as client:
            return await client.call_tool(tool, {
                "site_url": "sc-domain:example.com", "start_date": "2026-11-01", "end_date": "2026-11-30",
                "scope": "generativeAi", "search_type": search_type, **arguments,
            })

    result = asyncio.run(run_report())
    assert not result.isError
    payload = result.structuredContent
    assert payload["scope"] == "generativeAi"
    assert payload["search_type"] == search_type
    if tool == "get_site_summary":
        assert payload["metrics"] == metrics
    else:
        assert payload["items"] == [{"dimensions": dict(zip(dimensions, keys)), "metrics": metrics}]

    [(uri, method, raw_body, _)] = http.request_sequence
    assert method == "POST" and "/searchAnalytics/query" in uri
    body = json.loads(raw_body)
    assert body["scope"] == "generativeAi" and body["type"] == search_type
    assert body["dimensions"] == dimensions
    if "filters" in arguments:
        assert body["dimensionFilterGroups"][0]["filters"] == [
            {"dimension": "country", "operator": "equals", "expression": "CHE"}
        ]
        assert body["startRow"] == 10
    if "data_state" in arguments:
        assert body["dataState"] == "hourly_all"


@pytest.mark.parametrize(("platform", "profile_path", "handle", "search_type", "scope"), [
    ("youtube", "youtube.com/channel/UCExample", "@example", "web", "generativeAi"),
    ("instagram", "instagram.com/user/123456", None, "webMultimodal", "generativeAi"),
    ("tiktok", "tiktok.com/user/xyz", "@example", "discover", "generativeAi"),
    ("x", "x.com/user/7654321", None, "googleNews", "overall"),
    ("youtube", "youtube.com/channel/UCExample", None, "news", "overall"),
    ("instagram", "instagram.com/user/123456", "@example", "discover", "overall"),
])
def test_platform_from_discovery_to_google_performance(monkeypatch, platform, profile_path, handle, search_type, scope):
    site_url = "sc-creator-profile:" + profile_path
    details = {"platform": platform}
    if handle is not None:
        details["handle"] = handle
    profile = {"siteUrl": site_url, "permissionLevel": "siteFullUser", "platformProperty": details}
    website = {"siteUrl": "https://example.com/", "permissionLevel": "siteOwner"}
    metrics = {"clicks": 3, "impressions": 40, "ctr": 0.075}
    if search_type == "news" and scope == "overall":
        metrics["position"] = 4.5
    http = HttpMockSequence([
        ({"status": "200"}, json.dumps({"siteEntry": [profile, website]})),
        ({"status": "200"}, json.dumps(profile)),
        ({"status": "200"}, json.dumps({"rows": [metrics]})),
    ])
    service = build("searchconsole", "v1", http=http, static_discovery=True)
    def select_service(*, credentials, account):
        assert account == "work"
        return service
    monkeypatch.setattr(search_console, "get_search_console_service", select_service)

    async def report():
        async with create_connected_server_and_client_session(server.mcp) as client:
            listing = await client.call_tool("list_sites", {"account": "work"})
            assert not listing.isError
            items = listing.structuredContent["items"]
            assert items == [
                {"site_url": website["siteUrl"], "permission_level": "siteOwner"},
                {"site_url": site_url, "permission_level": "siteFullUser", "platform_property": details},
            ]
            selected = await client.call_tool("get_site", {"site_url": items[1]["site_url"], "account": "work"})
            assert not selected.isError
            assert selected.structuredContent == {"ok": True, "account": "work", **items[1]}
            result = await client.call_tool("get_site_summary", {
                "site_url": selected.structuredContent["site_url"], "account": "work",
                "start_date": "2026-11-01", "end_date": "2026-11-30", "search_type": search_type, "scope": scope,
            })
            assert not result.isError
            assert result.structuredContent["metrics"] == metrics

    asyncio.run(report())
    sites_path = "/webmasters/v3/sites"
    profile_path_encoded = sites_path + "/" + quote(site_url, safe="")
    assert [(method, urlsplit(uri).path) for uri, method, _, _ in http.request_sequence] == [
        ("GET", sites_path), ("GET", profile_path_encoded), ("POST", profile_path_encoded + "/searchAnalytics/query"),
    ]
    body = json.loads(http.request_sequence[-1][2])
    assert body["type"] == search_type and body["scope"] == scope


def test_ai_query_breakdown_returns_actionable_mcp_error():
    with pytest.raises(server.ToolError, match="invalid_arguments: .*queries"):
        server.query_performance(
            site_url="sc-domain:example.com", start_date="2026-11-01", end_date="2026-11-30",
            dimensions=["query"], scope="generativeAi",
        )


@pytest.mark.parametrize(
    ("tool_name", "backend_name", "arguments"),
    [
        ("health_check", "load_settings", {}),
        ("list_sites", "list_sites_data", {}),
        ("get_site", "get_site_data", {"site_url": "sc-domain:example.com"}),
        ("get_site_summary", "get_site_summary_data", {"start_date": "2026-04-01", "end_date": "2026-04-10"}),
        ("query_performance", "query_performance_data", {"start_date": "2026-04-01", "end_date": "2026-04-10"}),
        ("get_top_queries", "get_top_queries_data", {"start_date": "2026-04-01", "end_date": "2026-04-10"}),
        ("get_top_pages", "get_top_pages_data", {"start_date": "2026-04-01", "end_date": "2026-04-10"}),
        ("get_dimension_breakdown", "get_dimension_breakdown_data", {"start_date": "2026-04-01", "end_date": "2026-04-10", "dimension": "device"}),
        ("inspect_url", "inspect_url_data", {"inspection_url": "https://example.com/"}),
    ],
)
def test_all_tools_raise_sanitized_errors(monkeypatch, tool_name, backend_name, arguments) -> None:
    def fail(**kwargs):
        raise PermissionError(13, "private details", "/private/user/token.json")

    monkeypatch.setattr(server, "missing_required_env_vars", lambda: [])
    monkeypatch.setattr(server, backend_name, fail)

    with pytest.raises(server.ToolError, match="io_error") as error:
        getattr(server, tool_name)(**arguments)

    assert "private" not in str(error.value)
    assert "token.json" not in str(error.value)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (server.ConfigurationError("sensitive-marker"), "invalid_configuration"),
        (server.AuthenticationRequiredError("sensitive-marker"), "oauth_required"),
        (server.AuthenticationError("sensitive-marker"), "authentication_failed"),
        (ValueError("sensitive-marker"), "invalid_arguments"),
        (TimeoutError("sensitive-marker"), "request_timeout"),
        (RuntimeError("sensitive-marker"), "internal_error"),
    ] + [
        (HttpError(
            Response({"status": str(status)}),
            b'{"error":{"message":"sensitive-marker"}}',
            uri="https://example.com/private?access_token=sensitive-marker",
        ), code)
        for status, code in [
            (400, "google_request_failed"), (401, "oauth_required"),
            (403, "permission_denied"), (429, "quota_exceeded"),
            (503, "service_unavailable"),
        ]
    ],
)
def test_mcp_reports_sanitized_failures_as_errors(monkeypatch, caplog, error, code) -> None:
    def fail(**kwargs):
        raise error

    monkeypatch.setattr(server, "list_sites_data", fail)

    async def call_tool():
        async with create_connected_server_and_client_session(server.mcp) as client:
            result = await client.call_tool("list_sites", {})
            assert result.isError is True
            assert code in result.content[0].text
            assert "sensitive-marker" not in result.model_dump_json()

    asyncio.run(call_tool())
    assert "sensitive-marker" not in caplog.text


def test_mcp_preserves_successful_results_and_health_diagnostics(monkeypatch) -> None:
    monkeypatch.setattr(server, "list_sites_data", lambda **kwargs: {"count": 0, "items": []})
    monkeypatch.setattr(server, "missing_required_env_vars", lambda: ["GOOGLE_CLIENT_ID"])

    async def call_tools():
        async with create_connected_server_and_client_session(server.mcp) as client:
            result = await client.call_tool("list_sites", {})
            assert result.isError is False
            assert result.structuredContent == {"ok": True, "count": 0, "items": []}
            health = await client.call_tool("health_check", {})
            assert health.isError is False
            assert health.structuredContent["status"] == "missing_configuration"

    asyncio.run(call_tools())


def test_health_check_reports_missing_configuration(monkeypatch) -> None:
    monkeypatch.setattr(
        server,
        "missing_required_env_vars",
        lambda env=None: ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"],
    )

    result = server.health_check()

    assert result == {
        "ok": False,
        "status": "missing_configuration",
        "server_version": server.__version__,
        "missing_env_vars": ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"],
    }


def test_health_check_reports_ready_state(monkeypatch) -> None:
    monkeypatch.setattr(server, "missing_required_env_vars", lambda env=None: [])
    monkeypatch.setattr(
        server,
        "load_settings",
        lambda: SimpleNamespace(
            default_site_url="sc-domain:example.com",
            token_path="/tmp/token.json",
            oauth_port=0,
        ),
    )
    monkeypatch.setattr(
        server,
        "describe_auth_state",
        lambda settings=None, account=None: {
            "status": "ready",
            "token_path": "/tmp/token.json",
            "has_token_file": True,
        },
    )

    result = server.health_check()

    assert result["ok"] is True
    assert result["status"] == "ready"
    assert result["default_site_url"] == "sc-domain:example.com"
    assert "token_path" not in result


def test_health_check_uses_named_account(monkeypatch) -> None:
    captured = {}
    monkeypatch.setattr(server, "missing_required_env_vars", lambda env=None: [])
    monkeypatch.setattr(
        server,
        "load_settings",
        lambda: SimpleNamespace(
            default_site_url="sc-domain:example.com",
            token_path="/tmp/token.json",
            token_dir="/tmp",
            oauth_port=0,
        ),
    )

    def fake_describe_auth_state(settings=None, account=None):
        captured["account"] = account
        return {
            "status": "ready",
            "has_token_file": True,
        }

    monkeypatch.setattr(server, "describe_auth_state", fake_describe_auth_state)

    result = server.health_check(account="work")

    assert result["ok"] is True
    assert result["account"] == "work"
    assert captured["account"] == "work"


def test_list_sites_returns_wrapped_payload(monkeypatch) -> None:
    captured = {}

    def fake_list_sites_data(account=None):
        captured["account"] = account
        return {
            "account": account,
            "count": 1,
            "items": [
                {
                    "site_url": "sc-domain:example.com",
                    "permission_level": "siteOwner",
                }
            ],
        }

    monkeypatch.setattr(
        server,
        "list_sites_data",
        fake_list_sites_data,
    )

    result = server.list_sites(account="work")

    assert result["ok"] is True
    assert result["account"] == "work"
    assert captured["account"] == "work"
    assert result["count"] == 1
    assert result["items"][0]["site_url"] == "sc-domain:example.com"


def test_get_site_summary_returns_wrapped_payload(monkeypatch) -> None:
    captured = {}

    def fake_get_site_summary_data(**kwargs):
        captured.update(kwargs)
        return {
            "site_url": "sc-domain:example.com",
            "metrics": {
                "clicks": 10,
                "impressions": 100,
                "ctr": 0.1,
                "position": 2.5,
            },
            "meta": {"response_aggregation_type": "byProperty"},
        }

    monkeypatch.setattr(
        server,
        "get_site_summary_data",
        fake_get_site_summary_data,
    )

    result = server.get_site_summary(
        site_url="sc-domain:example.com",
        start_date="2026-04-01",
        end_date="2026-04-10",
        account="work",
    )

    assert result["ok"] is True
    assert result["metrics"]["clicks"] == 10
    assert captured["account"] == "work"


def test_query_performance_returns_wrapped_payload(monkeypatch) -> None:
    captured = {}

    def fake_query_performance_data(**kwargs):
        captured.update(kwargs)
        return {
            "site_url": "sc-domain:example.com",
            "items": [
                {
                    "dimensions": {"query": "seo agent"},
                    "metrics": {"clicks": 5, "impressions": 50, "ctr": 0.1, "position": 3.4},
                }
            ],
            "meta": {"rows_returned": 1},
        }

    monkeypatch.setattr(
        server,
        "query_performance_data",
        fake_query_performance_data,
    )

    result = server.query_performance(
        site_url="sc-domain:example.com",
        start_date="2026-04-01",
        end_date="2026-04-10",
        dimensions=["query"],
        account="work",
    )

    assert result["ok"] is True
    assert result["meta"]["rows_returned"] == 1
    assert captured["account"] == "work"


def test_get_top_queries_returns_wrapped_payload(monkeypatch) -> None:
    captured = {}

    def fake_get_top_queries_data(**kwargs):
        captured.update(kwargs)
        return {
            "site_url": "sc-domain:example.com",
            "dimensions": ["query"],
            "items": [],
            "meta": {"rows_returned": 0},
        }

    monkeypatch.setattr(
        server,
        "get_top_queries_data",
        fake_get_top_queries_data,
    )

    result = server.get_top_queries(
        site_url="sc-domain:example.com",
        start_date="2026-04-01",
        end_date="2026-04-10",
        account="work",
    )

    assert result["ok"] is True
    assert result["dimensions"] == ["query"]
    assert captured["account"] == "work"


def test_get_top_pages_returns_wrapped_payload(monkeypatch) -> None:
    captured = {}

    def fake_get_top_pages_data(**kwargs):
        captured.update(kwargs)
        return {
            "site_url": "sc-domain:example.com",
            "dimensions": ["page"],
            "items": [],
            "meta": {"rows_returned": 0},
        }

    monkeypatch.setattr(
        server,
        "get_top_pages_data",
        fake_get_top_pages_data,
    )

    result = server.get_top_pages(
        site_url="sc-domain:example.com",
        start_date="2026-04-01",
        end_date="2026-04-10",
        account="work",
    )

    assert result["ok"] is True
    assert result["dimensions"] == ["page"]
    assert captured["account"] == "work"


def test_get_dimension_breakdown_returns_wrapped_payload(monkeypatch) -> None:
    captured = {}

    def fake_get_dimension_breakdown_data(**kwargs):
        captured.update(kwargs)
        return {
            "site_url": "sc-domain:example.com",
            "dimensions": ["device"],
            "items": [],
            "meta": {"rows_returned": 0},
        }

    monkeypatch.setattr(
        server,
        "get_dimension_breakdown_data",
        fake_get_dimension_breakdown_data,
    )

    result = server.get_dimension_breakdown(
        site_url="sc-domain:example.com",
        start_date="2026-04-01",
        end_date="2026-04-10",
        dimension="device",
        account="work",
    )

    assert result["ok"] is True
    assert result["dimensions"] == ["device"]
    assert captured["account"] == "work"


def test_inspect_url_returns_wrapped_payload(monkeypatch) -> None:
    captured = {}

    def fake_inspect_url_data(**kwargs):
        captured.update(kwargs)
        return {
            "site_url": "sc-domain:example.com",
            "inspection_url": "https://example.com/page",
            "result": {"verdict": "PASS"},
        }

    monkeypatch.setattr(
        server,
        "inspect_url_data",
        fake_inspect_url_data,
    )

    result = server.inspect_url(
        site_url="sc-domain:example.com",
        inspection_url="https://example.com/page",
        account="work",
    )

    assert result["ok"] is True
    assert result["result"]["verdict"] == "PASS"
    assert captured["account"] == "work"


@pytest.mark.parametrize('state,auth_status', [
    ('ready', 'unknown'), ('refreshable', 'unknown'),
    ('oauth_required', 'unauthenticated'), ('invalid_token_file', 'unknown'),
])
def test_connection_status_never_confuses_local_tokens_with_live_access(monkeypatch, state, auth_status):
    monkeypatch.setattr(server, 'missing_required_env_vars', lambda: [])
    monkeypatch.setattr(server, 'load_settings', lambda: object())
    monkeypatch.setattr(server, 'describe_auth_state', lambda **kw: {
        'status': state, 'has_token_file': True, 'error': 'secret-marker',
    })
    result = server.connection_status()
    assert set(result) == {'server_version', 'configuration_status', 'auth_status', 'live_access', 'next_step'}
    assert result['server_version'] == server.__version__
    assert result['configuration_status'] == 'configured'
    assert result['auth_status'] == auth_status
    assert result['live_access'] == 'not_checked'
    assert 'secret-marker' not in str(result)


@pytest.mark.parametrize('error,configuration', [
    (server.ConfigurationError('secret-marker'), 'incomplete'),
    (PermissionError('secret-marker'), 'configured'),
])
def test_connection_status_sanitizes_failed_local_inspection(monkeypatch, error, configuration):
    monkeypatch.setattr(server, 'missing_required_env_vars', lambda: [])
    monkeypatch.setattr(server, 'load_settings', lambda: object())
    def fail(**kw):
        raise error
    monkeypatch.setattr(server, 'describe_auth_state', fail)
    result = server.connection_status()
    assert result['configuration_status'] == configuration
    assert result['auth_status'] == 'unknown'
    assert result['live_access'] == 'not_checked'
    assert 'secret-marker' not in str(result)


def test_connection_status_missing_configuration_does_not_read_tokens(monkeypatch):
    monkeypatch.setattr(server, 'missing_required_env_vars', lambda: ['GOOGLE_CLIENT_ID'])
    def forbidden(**kw):
        pytest.fail('Incomplete setup must not read tokens')
    monkeypatch.setattr(server, 'describe_auth_state', forbidden)
    result = server.connection_status()
    assert result['configuration_status'] == 'incomplete'
    assert result['auth_status'] == 'unknown'
    assert result['live_access'] == 'not_checked'


def test_connection_status_leaves_token_bytes_and_permissions_unchanged(tmp_path, monkeypatch):
    import json
    from flin_google_search_console_mcp import auth
    token = tmp_path / 'token.json'
    token.write_text(json.dumps({'token':'fixture-token','refresh_token':'fixture-refresh',
                                'client_id':'fixture-client','client_secret':'fixture-secret',
                                'expiry':'2000-01-01T00:00:00Z'}))
    token.chmod(0o600)
    monkeypatch.setenv('GOOGLE_CLIENT_ID', 'fixture-client')
    monkeypatch.setenv('GOOGLE_CLIENT_SECRET', 'fixture-secret')
    monkeypatch.setenv('GOOGLE_SEARCH_CONSOLE_TOKEN_PATH', str(token))
    before = (token.read_bytes(), token.stat().st_mtime_ns, token.stat().st_mode)
    def forbidden(*args, **kwargs):
        pytest.fail('Status must not call Google, refresh credentials or start OAuth')
    monkeypatch.setattr(auth, '_refresh_credentials', forbidden)
    monkeypatch.setattr(server, 'start_login', forbidden)
    monkeypatch.setattr(server, 'list_sites_data', forbidden)
    result = server.connection_status()
    assert result['configuration_status'] == 'configured'
    assert result['auth_status'] == 'unknown'
    assert result['live_access'] == 'not_checked'
    assert 'fixture-' not in str(result)
    assert (token.read_bytes(), token.stat().st_mtime_ns, token.stat().st_mode) == before
