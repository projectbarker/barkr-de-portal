"""Keep in-process bridge checks from changing later tests' database settings."""

import os
from unittest.mock import patch

import pytest


@pytest.fixture(autouse=True)
def isolated_environment():
    # The production bridge runs in its own process and sets PGOPTIONS to read-only.
    # SOT integration tests call it in-process; restore the actual environment after
    # each test so the loader suite can create its disposable PostgreSQL databases.
    with patch.dict(os.environ):
        yield
