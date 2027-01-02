"""Recent public BSE PDFs for newly enrolled, explicitly opted-in issuers."""
from datetime import datetime
from urllib.parse import urlsplit
import re

from bs4 import BeautifulSoup

from .http_client import pooled_session
from .main import INDIA_TZ, add_company_details


def dated_rows(company, rows):
    """Match the same attachment across sources even when the mirror lacks NEWSID."""
    since = datetime.fromisoformat(company["screener_backup_since"])
    result = []
    for row in rows:
        stamp = datetime.fromisoformat(row["_published"])
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=INDIA_TZ)
        if stamp < since:
            continue
        filename = row.get("ATTACHMENTNAME")
        if filename:
            row = {**row, "_id": "bse-pdf:" + filename.lower()}
        result.append(row)
    return result


def recent(company):
    code = int(company["scrip_code"])
    response = pooled_session().get(f"https://www.screener.in/company/{code}/", timeout=(5, 15))
    response.raise_for_status()
    tab = BeautifulSoup(response.content, "html.parser").select_one("#company-announcements-tab")
    if tab is None:
        raise ValueError("No recent announcements section")
    expected = urlsplit(company["announcement_url"])
    if not any(urlsplit(a["href"]).hostname == "www.bseindia.com" and
               urlsplit(a["href"]).path.rstrip("/").lower() == expected.path.rstrip("/").lower()
               for a in tab.select("a[href]")):
        raise ValueError("Recent filings did not match the enrolled BSE issuer")
    rows = []
    for link in tab.select("li a[href]"):
        match = re.fullmatch(r"https://www\.bseindia\.com/stockinfo/AnnPdfOpen\.aspx\?Pname=([a-z0-9_-]+\.pdf)",
                             link["href"], re.I)
        if not match:
            continue
        stamp = datetime.fromisoformat(link.select_one("time[datetime]")["datetime"])
        subject = " ".join(s.strip() for s in link.find_all(string=True, recursive=False)).strip()
        if stamp.tzinfo is None or not subject:
            raise ValueError("Missing date offset or subject on recent filing")
        item = add_company_details({
            "NEWSSUB": subject, "DT_TM": stamp.astimezone(INDIA_TZ).isoformat(),
            "CATEGORYNAME": "BSE filing via Screener (backup)", "ATTACHMENTNAME": match[1],
        }, company)
        rows.append({**item, "_pdf_url": link["href"]})
    if not rows:
        raise ValueError("No dated BSE attachments found")
    return sorted(rows, key=lambda r: r["_published"])
