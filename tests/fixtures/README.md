# Test fixtures

Recorded responses of the public career APIs (December 2026), **trimmed** for the tests:

* Only a few postings per source and only the fields the adapters read.
* Every description is replaced by a short placeholder, so no third-party posting texts are
  redistributed in this repository. Titles, IDs and locations are kept because the adapters'
  filtering logic depends on them.
* No personal data (recruiter or employee widgets are removed).

Synthetic changes, so the tests cover all branches:

* `greenhouse/jobs.json`: `application_deadline` of the first job is set to `2027-01-31`.
* `workday/search.json`: two postings with ID `JR999001`/`JR999002` are synthetic (a German
  "Internal ..." title that must be filtered out, and a German working-student posting).
* `workday/detail_de.json`: synthetic details for `JR999002`.

Tests never send live requests; `respx` intercepts every HTTP call.
