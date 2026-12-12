# MCP Usage Guide

Use this guide when operating `flin-google-search-console-mcp` from Claude or MCP Inspector.

## Recommended call order

1. Run `health_check`
2. If needed, call `start_google_login` and open the returned link yourself. Check `google_login_status` before running `list_sites`
3. If needed, set or pass the correct `site_url`
4. Run `get_site_summary` for a quick baseline
5. Run `get_top_queries` or `get_top_pages` for common investigations
6. Run `query_performance` for custom dimensions, filters, and pagination
7. Run `inspect_url` for URL-level indexability and canonical details

## Auth behavior

- Data tools never open a browser. Request a short-lived link with `start_google_login` and open it on the computer running the MCP.
- Tokens are stored locally by the MCP
- Access tokens refresh automatically
- If the stored refresh token fails, the MCP requires interactive OAuth again

## Property rules

- Use the exact property string from `list_sites`
- Domain properties look like `sc-domain:example.com`
- URL-prefix properties look like `https://www.example.com/`
- `inspect_url` requires the inspected URL to belong to the property

### Platform properties

Use `list_sites` to find a YouTube, Instagram, TikTok or X profile by
`platform_property.platform` and optional `handle`. Pass the exact returned
`site_url` to `get_site` for details or to a performance tool for metrics.
The ID can contain a channel or user identifier that differs from the handle.

| Question | Tool and inputs |
| --- | --- |
| Which Google properties belong to this account? | `list_sites`, optionally with `account` |
| Which profile does this ID identify? | `get_site` with the `sc-creator-profile:` ID from that list |
| How visible is the profile on Google? | `get_site_summary` with that ID and `search_type` such as `web`, `discover`, `news` or `googleNews` |
| Which profile content earned AI clicks? | `get_top_pages` with that ID, `scope: "generativeAi"` and `web`, `webMultimodal` or `discover` |

Platform history starts when the property is verified in Search Console. For AI
reports, the earliest possible date is the later of verification and 2026-05-18.
To compare a website and a profile, query each exact ID for the same period and
search type. Property owners configure the separate daily BigQuery bulk export
in Search Console settings. [Google's announcement](https://developers.google.com/search/blog/2026/12/search-console-api-ai-platforms)

## Search Analytics usage guidance

- `get_site_summary` is the fastest answer for overall visibility
- `get_top_queries` is the right starting point for keyword questions
- `get_top_pages` is the right starting point for landing-page questions
- `get_dimension_breakdown` is the quick helper for `country`, `device`, `searchAppearance`, or `date`
- `query_performance` is the full-power tool when you need combinations, filters, or paging

### Generative AI performance

Pass `scope: "generativeAi"` to `get_site_summary`, `get_top_pages`,
`get_dimension_breakdown` or `query_performance`. Choose `web` (text searches),
`webMultimodal` (such as Google Lens) or `discover`. Search combines AI Overviews
and AI Mode. The API provides clicks, impressions and CTR from 2026-05-18.
Individual search queries and average position are unavailable.
[Google API announcement](https://developers.google.com/search/blog/2026/12/search-console-api-ai-platforms)

| Search type | Group by | Filter by |
| --- | --- | --- |
| `web`, `webMultimodal` | Page, country, device, date, hour | Page, country, device |
| `discover` | Page, country, date, hour | Page, country |

Use `start_date` and `end_date` for the date range and `data_state: "hourly_all"`
for hourly rows. The following `query_performance` arguments request AI performance
by page for searches in Switzerland.

```json
{
  "site_url": "sc-domain:example.com",
  "start_date": "2026-11-01",
  "end_date": "2026-11-30",
  "scope": "generativeAi",
  "search_type": "web",
  "dimensions": ["page"],
  "filters": [{"dimension": "country", "expression": "CHE"}]
}
```

CTR is a fraction (`0.025` means 2.5%). To calculate the AI share of impressions,
divide the AI property total by the `overall` total for the same period and search
type. Overall already includes AI. An empty AI report has `meta.rows_returned: 0`
and an AI summary then returns `metrics: null`. Report the share only when both
totals are available and the denominator is positive.

## Useful dimensions

- `query`
- `page`
- `date`
- `device`
- `country`
- `searchAppearance`

## Common error handling

Failed tool calls return an MCP error (`isError: true`) with a stable error code
and a sanitized message. Raw Google responses, credentials, and local paths are
not included. Successful data responses keep their `ok: true` JSON payload.
`health_check` can successfully report an unready state (`ok: false`) without
being a failed tool call.

`invalid_configuration`:

- check the OAuth configuration and account name
- omit `account` for the default account; named accounts cannot alias its token file

`authentication_failed` / `io_error`:

- check saved credentials and token storage permissions
- use a token directory owned by you that other users cannot write to
- existing directory permissions are never changed automatically

`missing_configuration`:

- `GOOGLE_CLIENT_ID` or `GOOGLE_CLIENT_SECRET` is missing

`oauth_required`:

- no usable token exists yet
- the first interactive login has not been completed
- the stored token is no longer usable and the browser flow must run again

`permission_denied`:

- the Google account used during OAuth does not have access to the property

`invalid_site_url`:

- the property string is missing, malformed, or not accessible

`quota_exceeded`:

- the Search Console API refused the request because a quota limit was hit

## Output quality checklist

- Always state which `site_url` was used
- Do not assume a property type from a free-form domain string
- Treat Search Analytics as ranked result sets, not complete exports
- Use `inspect_url` before making hard claims about indexing for a single page
