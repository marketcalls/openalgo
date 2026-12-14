"""Commands inside the Docker image, where no box for a command can start.

CI's docker-build job runs this file inside the built image, once as shipped
(no bubblewrap) and once with bubblewrap installed, with ``OA_EXPECT_COMMAND_BOX``
naming the reason the command box must give there. Outside a container it skips;
inside one, a run without ``OA_EXPECT_COMMAND_BOX`` fails.
"""

from __future__ import annotations

import os

import pytest

from services.agent.commands import sandbox
from utils import install_kind


def test_no_command_box_starts_in_this_container() -> None:
    if not install_kind.in_container():
        pytest.skip("CI runs this inside the built image")
    expected = os.environ.get("OA_EXPECT_COMMAND_BOX")
    assert expected, "set OA_EXPECT_COMMAND_BOX to the reason the command box gives in this image"

    found = sandbox._detect()

    assert found.state != sandbox.ON
    assert found.reason == expected, found
