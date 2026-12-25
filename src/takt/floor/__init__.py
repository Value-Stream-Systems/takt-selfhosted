"""Takt Floor — shop-floor data capture (clock, job start/stop, output, downtime).

Phase 1 is capture + visibility only: everything lands in a local SQLite file
and is surfaced through /api/floor/*. NAV posting is a later phase that reads
from these tables.
"""
