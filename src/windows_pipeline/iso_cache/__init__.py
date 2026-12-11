"""Read-only freshness checking for the shared ISO cache.

local.py    what is on disk (the only module that reads the cache)
http.py     bounded HTTP (the only module that opens a network connection)
sources.py  the artifact table, and how each vendor is asked what is current
evaluate.py the rules turning evidence into a status (pure, no I/O)

Nothing in this package writes to the cache. Design and evidence:
project_documentation/ISO_CACHE_FRESHNESS_PLAN.md
"""
