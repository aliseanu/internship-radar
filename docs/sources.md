# Data sources

Every source is checked **before** it is added. A source is only used if

1. the postings are publicly accessible without login,
2. `robots.txt` does not disallow the endpoints we call (evaluated per RFC 9309),
3. the terms of use do not prohibit automated access,
4. it does not sit behind bot protection or CAPTCHAs.

Rules that apply to all sources: at most one successful run per 20 hours (enforced in code),
a pause of at least 2 s between requests to the same host, an honest User-Agent
(`PraktikumsRadar/0.1 (+https://github.com/aliseanu)`), only posting data is stored (no recruiter
names, no employee widgets), and full posting texts are not republished. If a source blocks us
(401/403/CAPTCHA), it is skipped and the run log records why; there is no retry and no workaround.

`python -m radar sources check` re-evaluates robots.txt for every configured company.

## Results of the check (2026-12-14)

| Source type | Endpoint(s) called | robots.txt | Terms of use | Decision |
|---|---|---|---|---|
| Greenhouse | `GET boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true` | only `/embed/` disallowed → allowed | Official, documented public Job Board API for publishing a company's jobs; docs mention rate limiting only | **Used** |
| Eightfold | `GET {host}/api/pcsx/search`, `GET {host}/api/pcsx/position_details` | `Disallow: /` but explicit `Allow: /api/pcsx` → allowed (longest match, RFC 9309) | see per company below | **Used** |
| Workday | `POST {tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs`, `GET .../{externalPath}` | `/wday/` not disallowed → allowed | depends on the company's own terms, see below | **Used per company** |

Note: Greenhouse's EU host (`boards-api.eu.greenhouse.io`) did not resolve; Capgemini's board
works on the main host.

### Per company

| Company | Source | Terms checked | Finding | Status |
|---|---|---|---|---|
| Databricks | Greenhouse | Greenhouse Job Board API docs | public API intended for job publishing | active |
| Celonis | Greenhouse | Greenhouse Job Board API docs | as above | active |
| Capgemini Deutschland | Greenhouse | Greenhouse Job Board API docs | as above | active |
| Vodafone | Eightfold | career-site footer (privacy policy only, no terms of use linked) | no prohibition found | active |
| Deutsche Telekom | Eightfold | career-site footer (imprint/disclaimer returned HTTP 403, not readable) | no prohibition found in readable content | active |
| Microsoft | Eightfold | microsoft.com Terms of Use | scraping ban applies to Microsoft's AI services only; no general crawler ban | active |
| Infineon | Eightfold | infineon.com Terms of Use (linked from the career site) | no automated-access ban; materials may be used for informational, non-commercial purposes with attribution | active |
| Salesforce | Workday | salesforce.com website Terms of Service | no robot/scraper/data-mining clause found | active |
| NVIDIA | Workday | nvidia.com Terms of Service, section 3.2 (f) | **prohibits robots, spiders, scrapers, crawlers and data-mining tools** | **excluded** |
| Adobe | Workday | Adobe General Terms of Use, section 6.18 | **prohibits data mining and similar data gathering/extraction** | **excluded** |
| Tesla | – | – | strong bot protection | **excluded** |

Excluded companies stay in `config/companies.yaml` with `active: false` and the reason, so the
decision is documented and not revisited by accident.

### Observations from the first run (2026-12-14)

* 8 active companies, 301 HTTP requests, about 10 minutes (2 s pause per host).
* Microsoft returned no matching student postings for Germany. Manual follow-up requests were
  answered with HTTP 200 and the text "Please try again later" (rate limiting after a few quick
  manual requests), so probing was stopped. The client now reports such non-JSON answers as a
  clear source error. To verify in a later daily run whether Microsoft's `location` filter needs a
  different value.
* Salesforce's internship site currently lists no postings in Germany.

### Limits of this check

This is a careful good-faith review by a student project, not legal advice. Terms can change;
the check is repeated when a source is added or behaves differently.
