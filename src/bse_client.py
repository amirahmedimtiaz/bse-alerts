from __future__ import annotations

import os
import re
import time
from datetime import date
from typing import Any

import requests

from .http_client import get_json


API_URL = "https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w"
PDF_BASE_URL = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/"
BSE_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/153.0.0.0 Safari/537.36"
)


def _fetch_page(params: dict, headers: dict, session: requests.Session | None) -> dict:
    """HTTP 200 can contain a temporary placeholder, and BSE/Akamai can return transient HTTP 400."""
    for attempt in range(3):
        try:
            payload = get_json(API_URL, params=params, headers=headers, session=session)
            if not isinstance(payload, dict) or not isinstance(payload.get("Table"), list):
                raise ValueError("BSE response is missing its announcement table")
            if any(not isinstance(row, dict) or not row.get("NEWSID")
                   for row in payload["Table"]):
                raise ValueError("BSE response contains a placeholder or an announcement without NEWSID")
            return payload
        except (ValueError, requests.HTTPError) as exc:
            if isinstance(exc, requests.HTTPError):
                status = exc.response.status_code if exc.response is not None else None
                if status != 400:
                    raise
            if attempt == 2:
                raise
            delay = 2 ** (attempt + 1)
            print(f"::warning::Invalid BSE page {params['pageno']}; retrying in {delay}s: {exc}",
                  flush=True)
            time.sleep(delay)
    raise AssertionError("unreachable")


def fetch_announcements(
    start_date: date,
    end_date: date,
    scrip_code: int = 544524,
    session: requests.Session | None = None,
) -> list[dict[str, Any]]:
    params = {
        "pageno": 1,
        "strCat": -1,
        "strPrevDate": start_date.strftime("%Y%m%d"),
        "strScrip": scrip_code,
        "strSearch": "P",
        "strToDate": end_date.strftime("%Y%m%d"),
        "strType": "C",
        "subcategory": -1,
    }
    user_agent = os.getenv("BSE_BROWSER_USER_AGENT", BSE_BROWSER_USER_AGENT)
    version = re.search(r"Chrome/(\d+)", user_agent)
    if not version:
        raise ValueError("BSE_BROWSER_USER_AGENT must be a Chrome browser user agent")
    headers = {
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": "https://www.bseindia.com",
        "Referer": "https://www.bseindia.com/",
        "Sec-CH-UA": f'"Google Chrome";v="{version[1]}", "Not_A Brand";v="8", "Chromium";v="{version[1]}"',
        "Sec-CH-UA-Mobile": "?0",
        "Sec-CH-UA-Platform": '"macOS"',
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-site",
        "User-Agent": user_agent,
    }
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    expected: int | None = None
    for page in range(1, 1001):
        params["pageno"] = page
        payload = _fetch_page(params, headers, session)
        rows = payload["Table"]
        totals = payload.get("Table1") or []
        if totals and totals[0].get("ROWCNT") is not None:
            expected = max(expected or 0, int(totals[0]["ROWCNT"]))
        if not rows:
            if expected is not None and len(result) < expected:
                raise ValueError(f"BSE incomplete pagination: {len(result)}/{expected}")
            return result
        before = len(result)
        for row in rows:
            if not isinstance(row, dict) or not row.get("NEWSID"):
                raise ValueError("BSE announcement is missing NEWSID")
            key = str(row["NEWSID"])
            if key not in seen:
                seen.add(key)
                result.append(row)
        if len(result) == before:
            raise ValueError("BSE repeated a page before pagination completed")
        if expected is not None and len(result) >= expected:
            return result
    raise ValueError("BSE pagination exceeded safety limit")


def fetch_today_announcements(
    scrip_code: int = 544524,
    today: date | None = None,
    session: requests.Session | None = None,
) -> list[dict[str, Any]]:
    current_date = today or date.today()
    return fetch_announcements(
        current_date, current_date, scrip_code=scrip_code, session=session
    )


def announcement_pdf_url(announcement: dict[str, Any]) -> str | None:
    filename = announcement.get("ATTACHMENTNAME")
    if not filename:
        return None
    return f"{PDF_BASE_URL}{filename}"


def announcement_page_url(announcement: dict[str, Any]) -> str:
    return announcement["_announcement_url"]
