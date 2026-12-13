"""Tell the trader when a newer OpenAlgo release is out, the same way on every install.

The check runs in OpenAlgo's own process, so Windows, macOS, Linux, Termux and
Docker behave alike, end to end:

1. ``checker`` asks GitHub for the latest release as the server starts and
   every twelve hours, in the background, and keeps the answer. The version
   comes from the release's name (``release``). ``OPENALGO_UPDATE_CHECK =
   'False'`` in ``.env`` turns it off.
2. The dashboard header reads that answer from ``GET /updates/status``
   (``blueprints/updates.py``, signed-in sessions only) and shows a badge with
   the release's highlights and the steps for this kind of install
   (``steps``, from ``utils.install_kind``).
3. ``notices`` logs the newer release once per process and raises one alert
   per version for the "OpenAlgo updates" group on /alerts, which Telegram and
   WhatsApp receive unless the trader unticks it.

Nothing is ever downloaded or installed.
"""
