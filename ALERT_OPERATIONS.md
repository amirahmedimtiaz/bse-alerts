# Alert operations

The production watchlist remains `companies.json`. The GitHub Actions worker
polls every five minutes for up to five hours, then explicitly dispatches its
successor. A cron watchdog also starts recovery runs. One concurrency group
prevents overlapping workers. Queued runs check out current main; active workers
notice changes to code or the watchlist before their next scan and hand off.
This substantially reduces dependence on cron dispatch, but does not guarantee
uptime during GitHub outages. The workflow has a 330-minute safety timeout.

To deploy: push the tested code to main, then dispatch `announcement-alert.yml`.
For an initial short verification run set `cycles=1`; its successor uses the
normal 60-cycle duration. Inspect the workflow summary and the `alert-state`
branch's `alerts.json`, including its `metadata` health entry. A running worker
is expected to stay in progress for hours. A cycle with fetch/send failures
checkpoints successful work and retries on the next five-minute cycle within
the same worker. Its health record and cycle summary continue to show failures;
a running workflow alone is not evidence of healthy coverage. A bounded worker
ending with unresolved failures exits nonzero, but sets `handoff=true` so its
successor can continue recovery. It waits the normal interval after its last
scan before handing off; it never rapidly self-dispatches on a bad response.
The watchdog supplies additional recovery (nominally every twenty minutes,
subject to GitHub schedule delays). Initialization and checkpoint failures stop
external delivery immediately and do not authorize automatic successor handoff.

To pause: set repository Actions variable `ALERTS_PAUSED` to `true`, then cancel
the current run. Cancellation intentionally does not dispatch a successor.
Setting the variable alone affects future jobs; the active job continues until
it is cancelled or finishes. Remove the variable or set it to `false` and
dispatch the workflow to resume. Do not delete the state branch.

## Collection and recovery

The scanner uses four threads, pooled per-thread HTTP sessions, at most two
requests/second per exchange host, bounded transient retries, and Retry-After
handling. BSE pagination checks the reported ROWCNT and detects repeated or
incomplete pages. An invalid response fails collection instead of marking it
as empty. NSE still relies on the history returned by its existing quote API;
upstream truncation/completeness is not proven by this application.

BSE can also return HTTP 200 with `{"Table":[{"Column1":1}]}` instead of
announcements. Malformed JSON/tables/rows are retried on the same page up to
three attempts with two- and four-second waits. Persistent invalid responses
remain collection failures, leave watermarks unchanged, and retry in subsequent
five-minute cycles. They must never be interpreted as zero announcements.

BSE's announcement API requires requests to carry the current website's
browser context (`Origin`, announcement-page `Referer`, and a browser user
agent). The default user agent was verified against the live API on 26 September
2026. If BSE changes its access checks, set `BSE_BROWSER_USER_AGENT` to a
verified working value and confirm a complete read-only scan before treating
the worker as recovered. A 403 does not advance the collection watermark.

Successful collection dates are stored per company. Every scan overlaps the
previous date; an outage spanning many days is recovered in seven-day chunks.
The watermark advances only for successfully collected companies. New companies
are baselined without historical email. On first migration, existing legacy IDs
are preserved and existing companies are checked from yesterday onward, so
previously missed recent filings can generate catch-up alerts. Earlier unknown
gaps are not automatically reconstructed. Corrected filings with the same ID
are not treated as new announcements.

For a new BSE subscription only, `screener_backup_since` sets an explicit
start timestamp with the India offset. If the API fails, the scanner checks
the issuer's public Screener announcements for recent linked BSE PDFs.
This is a limited, rolling list. The primary check stays failed and its
last success date stays unchanged. See `recent_backup` in the health report.
On recovery the scanner catches up from enrollment or the last BSE success.
These subscriptions deduplicate attachments by PDF filename across both
feeds and keep NEWSID for entries without attachments. Do not enable on
existing subscriptions without migrating their deduplication records.

## State and delivery

SQLite transactions hold the deduplication ledger, collection dates, outbox and
rolling email counts. Hosted workers restore/export a JSON snapshot on the
separate `alert-state` branch; production state no longer creates commits on
main. The original `state/seen_announcements.json` is retained for migration
and historical reference; it is no longer the live alert ledger. Git fast-forward
pushes provide durable checkpoints; transient push failures retry five times with 5/10/20/40-second waits and Git diagnostics are logged; conflicts stop delivery rather than
overwriting another writer. Do not run an independent production sender against
the same watchlist concurrently.

The outbox is persisted before sending. Each successful batch is checkpointed
before sending the next. Failed mail stays queued even after midnight and is
retried in subsequent cycles. A maximum of 20 announcements share an email,
each with its company, headline, date and source/PDF links. A single announcement
retains the original subject format. One authenticated SMTP connection is reused
per cycle. At most 450 emails are sent in a rolling 24 hours; excess batches stay
queued. This conservative cap does not account for messages sent outside this
worker or guarantee that Gmail will accept every message. SMTP errors remain
visible and retryable. Quota deferral is reported separately from an error.

Delivery is at-least-once. A crash after SMTP accepts a message but before its
remote checkpoint can repeat that batch. Stable Message-ID values help identify
duplicates but do not guarantee recipient-side suppression. Sent IDs are retained;
the snapshot grows over time. This is a practical persistent checkpoint backend
for the present deployment, not a demonstrated 5,000-company storage/feed design.

## Commands and limits

`python -m src.main validate` is read-only. `python -m src.main scan` sends a
single local cycle using `state/alerts.sqlite3`; it does not import live GitHub
state automatically. Do not use it to verify production delivery; use the
workflow. `python -m src.worker --cycles 1` uses the remote state branch and sends
real queued alerts. Secrets remain environment variables.

`python -m pytest -q -m 'not integration'` runs offline regression tests.
API integration tests are explicitly separate. More companies can be configured,
but 1,000–5,000-company five-minute coverage has not been load-tested. Default
request pacing alone requires at least ~8.3 minutes for 1,000 companies on one
exchange, before pagination and retries. For that scale, first verify an
exchange-wide feed or licensed provider and its allowed volume; then size the
worker and persistent database from measured latency/filing volume. Do not simply
raise concurrency to evade exchange limits.

GitHub references: [workflow dispatch](https://docs.github.com/en/actions/concepts/security/github_token),
[job limits](https://docs.github.com/en/actions/reference/limits), and
[public-repository billing](https://docs.github.com/en/actions/concepts/billing-and-usage).

## Alpex trade and ownership monitor

Production enables `ALPEX_MONITOR_ENABLED=true` inside the existing single-writer
worker. It adds official NSE bulk/block CSV downloads, SME PIT, SAST Regulation 29,
Regulation 31 encumbrances, shareholding XBRL, and capital-announcement history.
The current historical deal endpoint is `/api/historicalOR/bulk-block-short-deals`;
the retired `/api/historical/bulk-deals` must not be used. SME PIT uses
`/api/corporates-pit-gg?index=sme`, not the legacy equity-only PIT feed.

State remains schema v1: metadata `alpex-monitor-v1` retains source health and
versioned evidence; the `ALPEX:ownership` outbox shares the existing SMTP quota,
checkpoint ordering, and worker lock. The initial email summarizes 30 IST calendar
dates. Shareholding collection seeds up to one year for prior-period comparisons.
Other source history before activation is not claimed complete. A new or revised
capital filing is delivered through the existing corporate-announcement path,
with an Alpex subject, to avoid a duplicate copy from the ownership monitor.
Same-ID capital corrections are detected by the monitor and do generate one
correction email.

Every cycle overlaps the previous date; the first successful cycle each IST day
reconciles 30 days, and longer outages recover from the saved source date in
windows up to 365 days. Detection latency includes exchange publication delays,
worker runtime and hosting outages. Invalid/blocked responses do not advance source
watermarks. After 30 minutes of failures, coverage warnings enter the durable
outbox (maximum one per source per 24 hours); a subsequent recovery queues a notice.
If SMTP itself is unavailable, warnings also remain queued. GitHub failure notices
are the independent fallback; this is not an independent external uptime monitor.

Source files may be corrected; changed facts retain the original event and queue
a correction. Rows that disappear or whose participant identity changes cannot
be reliably matched as cancellations; they remain separate evidence. XBRL ratios
are raw fractions; shareholding changes are calculations in percentage points.
New/no-longer-disclosed holders do not prove complete entry/exit. Names and
categories overlap; never sum them. Unsupported XML schemas are coverage failures.

Generate a local HTML source guide, CSV and JSON from live read-only collection
(no email, no production-state writes):

```text
python -m src.alpex_report --output-dir reports
```

Export production evidence without polling NSE or sending mail:

```text
python -m src.alpex_report --remote --output-dir reports
```

The remote export requires authenticated `gh` access. Reports show source health,
original precision, source/document URLs, revisions and limitations. The remote
state is the durable archive; regenerate local artifacts with the second command.
To disable only this monitor, set the workflow flag false and deploy. Existing
corporate-announcement delivery and saved history remain intact. Delivery remains
at-least-once: a crash after SMTP acceptance but before checkpointing may repeat
an email; stable Message-IDs are not an exactly-once guarantee.

## Valuation (P/E) alerts

`.github/workflows/valuation-alert.yml` runs separately from the announcement
worker on weekdays during NSE hours (every 30 minutes, 09:15–15:15 IST, plus a
post-close check; GitHub schedule delays apply). `src/valuation_alert.py`
computes TTM P/E = NSE last price × NSE issued shares ÷ `ttm_pat_crore` from
`valuation_alerts.json`. It emails once when P/E drops below `max_pe` and
re-arms only after P/E recovers to `rearm_pe`. The first run sends a setup
confirmation. A newer NSE financial-results filing than `last_results_filed`
sends a one-time "update TTM earnings" email; until the config is updated,
trigger emails say the earnings basis is stale. Six consecutive quote failures
send one health email. State lives in `state.json` on the `valuation-alert-state`
branch. Pause with repository variable `VALUATION_ALERTS_PAUSED=true`.
After each results filing, update `ttm_pat_crore`, `earnings_through`,
`ttm_basis`, `results_source` and `last_results_filed`, then push to main.
