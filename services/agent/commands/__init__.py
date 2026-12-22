"""Bots that run commands on this computer.

Commands are off for every bot until the trader turns them on for it; once on
they run at the bot's approval level (:mod:`services.agent.approval_levels`),
which the trader can set for the bot or for one chat.

- :mod:`.levels`: what each level means for a command on each model kind, and
  the :class:`~.levels.CommandGrant` one turn runs under.
- :mod:`.settings`: a bot's switch, approval level and working folder.
- :mod:`.shell` and :mod:`.runner`: how an API model's command runs, with a
  scrubbed environment, a time limit, an output cap, and its whole process
  tree killed on Stop.
- :mod:`.sandbox`: the Linux bubblewrap sandbox that hides OpenAlgo's folder,
  and its self-check.
- :mod:`.rules`: saved exact commands.
- :mod:`.asking`: the card that asks the trader, for every model kind.

SECURITY: a command runs as OpenAlgo's own user. Only on Linux with bubblewrap
is OpenAlgo's folder hidden from it; on Windows and macOS a command at Full
access can read OpenAlgo's files, the ``.env`` keys and the database. That is
the open risk the setting's warning states.
"""
