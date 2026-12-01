"""Opt-in, read-only access to public USAJOBS Search pages."""

import json
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

SEARCH_HOST = "data.usajobs.gov"
SEARCH_URL = f"https://{SEARCH_HOST}/api/Search"
MAX_PAGE_SIZE = 500
MAX_QUERY_RESULTS = 10_000


class USAJOBSSearchError(RuntimeError):
    """The search could not be completed."""


class USAJOBSConfigurationError(USAJOBSSearchError):
    """The search requires an issued API key and its registration email."""


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def search_public_jobs(*, keyword="", location="", page=1, page_size=25):
    """Return the API's SearchResult object for a single public search page."""
    if type(page_size) is not int or not 1 <= page_size <= MAX_PAGE_SIZE:
        raise ValueError("page_size must be an integer between 1 and 500")
    if (
        type(page) is not int
        or page < 1
        or (page - 1) * page_size >= MAX_QUERY_RESULTS
    ):
        raise ValueError("page must start within the first 10,000 results")

    email = os.environ.get("USAJOBS_EMAIL", "").strip()
    key = os.environ.get("USAJOBS_API_KEY", "").strip()
    if not all(value and value.isascii() and value.isprintable() for value in (email, key)):
        raise USAJOBSConfigurationError(
            "Set USAJOBS_EMAIL and USAJOBS_API_KEY to the registered email and issued key."
        )

    query = {"WhoMayApply": "Public", "Page": page, "ResultsPerPage": page_size}
    if keyword:
        query["Keyword"] = keyword
    if location:
        query["LocationName"] = location

    request = Request(
        f"{SEARCH_URL}?{urlencode(query)}",
        headers={
            "Host": SEARCH_HOST,
            "User-Agent": email,
            "Authorization-Key": key,
            "Accept": "application/json",
        },
        method="GET",
    )
    try:
        with build_opener(_RejectRedirects()).open(request, timeout=15) as response:
            payload = json.load(response)
    except HTTPError as exc:
        with exc:
            status = exc.code
        if status in (401, 403):
            raise USAJOBSSearchError(f"USAJOBS rejected authorization (HTTP {status}).") from None
        if status == 429:
            raise USAJOBSSearchError("USAJOBS throttled the search (HTTP 429).") from None
        raise USAJOBSSearchError(f"USAJOBS search failed (HTTP {status}).") from None
    except OSError:
        raise USAJOBSSearchError("USAJOBS search failed during transport.") from None
    except (ValueError, RecursionError):
        raise USAJOBSSearchError("USAJOBS returned invalid JSON.") from None

    result = payload.get("SearchResult") if isinstance(payload, dict) else None
    if not isinstance(result, dict) or not isinstance(result.get("SearchResultItems"), list):
        raise USAJOBSSearchError("USAJOBS returned an unexpected search response.")
    return result
