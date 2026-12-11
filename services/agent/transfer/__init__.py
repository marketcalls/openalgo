"""Moving an agent: one file with every bot and what each learned, and its import.

An export is a zip in the ``openalgo.agent`` format (:mod:`.exporter`). An import
reads that, an older one-bot file, another assistant's own export or a folder of
Agent Skills into one shape (:mod:`.package`), shows the trader what it would
add, merge or skip (:mod:`.plan`), and adds it all in one transaction
(``database.agent_transfer_db``).

Security invariants: no key, token, password, pairing or vault value is ever
written to a file; every text is masked on the way out and again on the way in;
nothing imported can trade, run or call out until the trader turns it on here.
"""
