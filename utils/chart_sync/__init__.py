"""Chart sync: the web's /trading setup, saved to the server for devices to read.

``document`` checks and normalises what the web saves and holds the secrets
rule; ``credentials`` reads, strictly, every credential the server holds, so
none of them is stored or served. The store lives in
``database/chart_sync_db.py`` and the rules for a save and a device's read in
``services/chart_sync_service.py``. The design is ``docs/prd/chart-sync.md``.
"""
