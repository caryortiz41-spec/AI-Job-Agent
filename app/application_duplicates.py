import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode


def normalize_text(value):
    return re.sub(
        r"[^a-z0-9]+",
        " ",
        (value or "").casefold()
    ).strip()


def normalize_url(value):
    if not value:
        return ""

    value = value.strip()

    try:
        parts = urlsplit(value)

        if not parts.scheme or not parts.netloc:
            return ""

        parameters = parse_qsl(
            parts.query,
            keep_blank_values=True
        )

        tracking_keys = {
            "ref", "source", "utm_source",
            "utm_medium", "utm_campaign",
            "utm_content", "utm_term",
            "fbclid", "gclid"
        }

        important_parameters = sorted(
            (key, value)
            for key, value in parameters
            if key.lower() not in tracking_keys
        )

        return urlunsplit((
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/"),
            urlencode(important_parameters),
            ""
        ))
    except ValueError:
        return ""


def compare_jobs(first, second):
    if first["id"] == second["id"]:
        return "same", "Same database job ID"

    first_url = normalize_url(first["url"])
    second_url = normalize_url(second["url"])

    if first_url and second_url and first_url == second_url:
        return "duplicate", "Identical application URL"

    same_company = (
        normalize_text(first["company"]) ==
        normalize_text(second["company"])
    )

    same_title = (
        normalize_text(first["title"]) ==
        normalize_text(second["title"])
    )

    same_location = (
        normalize_text(first["location"]) ==
        normalize_text(second["location"])
    )

    if same_company and same_title and same_location:
        return "needs_review", "Matching company, title, and location"

    return "distinct", "No confirmed duplicate"
