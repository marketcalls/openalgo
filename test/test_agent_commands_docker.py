"""Commands inside the Docker image, where no box for a command can start.

CI's docker-build job runs this file inside the built image, once as shipped
(no bubblewrap) and once with bubblewrap installed, with ``OA_EXPECT_COMMAND_BOX``
naming the reason the command box must give there. Anywhere else it skips.
"""

from __future__ import annotations

import os

import pytest

from services.agent.commands import sandbox
from services.agent.engines import discovery

EXPECTED = os.environ.get("OA_EXPECT_COMMAND_BOX")


@pytest.mark.skipif(not EXPECTED, reason="CI runs this inside the built image")
def test_no_command_box_starts_in_this_container() -> None:
    assert discovery.in_docker(), "OpenAlgo does not see itself inside Docker"

    found = sandbox._detect()

    assert found.state != sandbox.ON
    assert found.reason == EXPECTED, found
