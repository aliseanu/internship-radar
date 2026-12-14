# Data sources

Every source is checked **before** it is added. A source is only used if

1. the postings are publicly accessible without login,
2. `robots.txt` does not disallow the endpoints we call,
3. the terms of use do not prohibit automated access,
4. it does not sit behind bot protection or CAPTCHAs.

Rules that apply to all sources: at most one run per day, a pause between requests, an honest
User-Agent with the project name, only posting data is stored (no recruiter names or contacts).
If a source blocks us, it is skipped and the run log records why.

| Source type | Endpoint(s) | robots.txt | Terms of use | Checked on | Decision |
|---|---|---|---|---|---|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/{token}/jobs` | _pending (M2)_ | _pending_ | – | – |
| Eightfold | `{host}/api/pcsx/search`, `/api/pcsx/position_details` | _pending (M2)_ | _pending_ | – | – |
| Workday | `{tenant}.{wdN}.myworkdayjobs.com/wday/cxs/...` | _pending (M2)_ | _pending_ | – | – |
| Tesla | – | – | – | – | **Excluded**: strong bot protection |
