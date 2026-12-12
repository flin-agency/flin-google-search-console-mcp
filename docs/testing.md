# Testing Guide

## Claude Code plugin

After editing the server, root README, privacy policy, support file or icon, run
`uv run --locked python scripts/build_plugin.py --sync`. Commit the generated
`plugin/runtime/` files and copied documents together with their source changes.
CI runs `--check` to reject stale copies; the directory reads these files directly.
Plugin-only configuration and README changes are made directly in `plugin/`.

Run the pinned official validator with
`node node_modules/@anthropic-ai/claude-code/cli-wrapper.cjs plugin validate plugin --strict`
after `npm ci --ignore-scripts`. The wrapper invokes the platform binary installed
as an optional dependency, without needing npm install scripts or a global upgrade.

Build with `uv run --locked python scripts/build_plugin.py` and test the ZIP with
`uv run --locked python scripts/check_plugin.py dist/plugin`. The smoke test
uses dummy credentials, an isolated token location and a path containing spaces.
It also verifies that the plugin's virtual environment lives outside its source.
For the final live test, use [directory-review-tests.md](directory-review-tests.md).

This guide covers how to test `flin-google-search-console-mcp` from zero to production confidence.

## Test levels

1. Local static and unit tests
2. Local MCP runtime test with Inspector
3. End-to-end test in Claude using `uvx`
4. CI test on each push or pull request

## 1) Local static and unit tests

Run these first on every change:

```bash
uv sync --locked --extra dev
python3 -m pytest
python3 -m compileall src
uv build
```

Desktop bundle validation additionally requires Node.js from `.nvmrc`:

```bash
npm ci --ignore-scripts
uv run --locked python scripts/build_mcpb.py
uv build --out-dir dist/python
uv run --locked python scripts/check_mcpb.py dist/mcpb --wheel dist/python
uv run --locked python scripts/check_updates.py
```

This validates the manifest, extracts and starts the bundle, and checks the MCP
handshake and tools using dummy credentials. It never opens OAuth or reads
existing Google tokens. CI runs these checks on Linux, macOS and Windows. A real
Claude Desktop installation and Google sign-in remain manual release checks.

What this validates:

- config validation
- token-management logic
- Search Analytics request and response mapping
- server tool payloads
- Python syntax and package buildability

## 2) Local MCP runtime test with Inspector

Requires Node.js v25.8.1+.

### 2.1 Export credentials in your shell

```bash
export GOOGLE_CLIENT_ID="..."
export GOOGLE_CLIENT_SECRET="..."
export GOOGLE_SEARCH_CONSOLE_SITE_URL="sc-domain:example.com"
```

Optional:

```bash
export GOOGLE_SEARCH_CONSOLE_TOKEN_PATH="$HOME/.config/flin-google-search-console-mcp/token.json"
export GOOGLE_SEARCH_CONSOLE_OAUTH_PORT="0"
```

### 2.2 List tools

```bash
npx -y @modelcontextprotocol/inspector --cli \
  uv run flin-google-search-console-mcp \
  --method tools/list
```

Expected:

- `connection_status`
- `health_check`
- `list_sites`
- `get_site`
- `get_site_summary`
- `query_performance`
- `get_top_queries`
- `get_top_pages`
- `get_dimension_breakdown`
- `inspect_url`

### 2.3 Health check

```bash
npx -y @modelcontextprotocol/inspector --cli \
  uv run flin-google-search-console-mcp \
  --method tools/call \
  --tool-name health_check
```

Expected on a fresh machine:

- either `status = "oauth_required"` before login
- or `status = "ready"` after login

### 2.4 Complete the interactive login

Run a tool that requires Search Console access, for example:

```bash
npx -y @modelcontextprotocol/inspector --cli \
  uv run flin-google-search-console-mcp \
  --method tools/call \
  --tool-name list_sites
```

Expected:

- Copy the link from `start_google_login` into the intended browser profile on the same computer
- You complete Google login and consent
- The MCP writes a local token file

### 2.5 Smoke-test the main tools

Site summary:

```bash
npx -y @modelcontextprotocol/inspector --cli \
  uv run flin-google-search-console-mcp \
  --method tools/call \
  --tool-name get_site_summary \
  --tool-arg site_url=sc-domain:example.com \
  --tool-arg start_date=2026-04-01 \
  --tool-arg end_date=2026-04-20
```

Top queries:

```bash
npx -y @modelcontextprotocol/inspector --cli \
  uv run flin-google-search-console-mcp \
  --method tools/call \
  --tool-name get_top_queries \
  --tool-arg site_url=sc-domain:example.com \
  --tool-arg start_date=2026-04-01 \
  --tool-arg end_date=2026-04-20 \
  --tool-arg row_limit=10
```

Page breakdown:

```bash
npx -y @modelcontextprotocol/inspector --cli \
  uv run flin-google-search-console-mcp \
  --method tools/call \
  --tool-name query_performance \
  --tool-arg site_url=sc-domain:example.com \
  --tool-arg start_date=2026-04-01 \
  --tool-arg end_date=2026-04-20 \
  --tool-arg dimensions='["page"]' \
  --tool-arg row_limit=10
```

URL inspection:

```bash
npx -y @modelcontextprotocol/inspector --cli \
  uv run flin-google-search-console-mcp \
  --method tools/call \
  --tool-name inspect_url \
  --tool-arg site_url=sc-domain:example.com \
  --tool-arg inspection_url=https://example.com/blog/seo-agent
```

## 3) End-to-end test in Claude (uvx)

Use this config:

```json
{
  "mcpServers": {
    "flin-google-search-console-mcp": {
      "command": "uvx",
      "args": ["--refresh-package", "flin-google-search-console-mcp", "--prerelease", "disallow", "flin-google-search-console-mcp>=0.1.8,<0.2"],
      "env": {
        "GOOGLE_CLIENT_ID": "xxx",
        "GOOGLE_CLIENT_SECRET": "xxx",
        "GOOGLE_SEARCH_CONSOLE_SITE_URL": "sc-domain:example.com"
      }
    }
  }
}
```

Then ask Claude:

1. `Run health_check`
2. `List my available Search Console sites`
3. `Show me a site summary for the last 28 days`
4. `Show me the top 10 queries`
5. `Inspect https://example.com/some-page`

## 4) Common failures and fixes

`missing_configuration`:

- one or more required env vars are missing
- fix: compare with `.env.example`

`oauth_required`:

- no valid local token exists
- fix: run an auth-required tool and complete browser login

`permission_denied`:

- the OAuth account lacks access to the property
- fix: check Search Console property permissions

`quota_exceeded`:

- the API quota was hit
- fix: retry later or reduce request volume

## Recommended release gate

Before each release:

- `python3 -m pytest`
- `python3 -m compileall src`
- `uv build`
- one live OAuth smoke test
- one Search Analytics smoke test
- one URL Inspection smoke test

## Auto-update acceptance

The candidate wheel override tests unpublished server code without changing the
distributed manifest. After PyPI publication, run the smoke test without `--wheel`
to verify the actual PyPI route. `check_updates.py` uses a private local index
and one unchanged launcher/cache: 0.1.8 -> 0.1.10, ignoring 0.1.11rc1, 0.2.0 and 1.0.0. Nothing is
published and no Google account is accessed by this test.

The fixture asserts unchanged OAuth settings and token bytes/mtime/permissions
across the update, then stops its HTTP index and checks an explicit `--offline`
fallback with refresh flags removed. `connection_status` tests forbid refresh,
browser sign-in and Google access. Missing/local/invalid tokens never claim live
authentication. Native Apple Silicon process tests, Linux/Windows CI and live
Claude UI/customer-account acceptance are distinct; record which actually ran.
