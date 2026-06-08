"""Hard bounds on every call to a client's API (API_DATASOURCES.md).

Expressed in records and bytes first, pages last: a page means nothing from
one API to the next (SAP B1 Service Layer serves 20 records a page by default,
others serve 1 000), so a page count alone would bound nothing.
"""

REQUEST_TIMEOUT_SECONDS = 20
MAX_PAGE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_BYTES = 50 * 1024 * 1024
# Only a guard against a pagination that loops — the record caps below are
# what normally stop a fetch.
MAX_PAGES = 50
MAX_REDIRECTS = 3

INTROSPECTION_SAMPLE_RECORDS = 500
PROFILING_SAMPLE_RECORDS = 5_000
PREVIEW_SAMPLE_RECORDS = 10_000
QUICK_PREVIEW_RECORDS = 100

# A 429/503 whose Retry-After asks for at most this long is retried once;
# anything longer fails. An interactive request never waits long.
MAX_RETRY_AFTER_SECONDS = 10

# Largest page asked of an OData server (`Prefer: odata.maxpagesize`).
ODATA_MAX_PAGE_SIZE = 1_000
