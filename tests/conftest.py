"""Shared test setup: keep every test independent of the developer's machine."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path_factory, monkeypatch):
    """Point the user's home at an empty folder.

    Datalens looks for ``~/.datalens/`` (user-global connections, secrets, config). Without this, a test would
    pick up whatever the person running it has saved there, and pass or fail depending on the machine.
    """
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))  # Windows
    for var in ("DATALENS_CONFIG_DIR", "DATALENS_HOME"):
        monkeypatch.delenv(var, raising=False)
    yield
