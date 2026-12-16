"""
Shared fixtures.

Nothing here changes what the code does -- it resets the caches that the code
deliberately keeps for the life of the process, so that one test's answer
cannot become another test's starting point.
"""
import os

import pytest

if os.environ.get("TEST_ON_POSTGRES"):
    from tests import pg_mode
    pg_mode.reset_database()
    pg_mode.install()

from services import azure_metrics


@pytest.fixture(autouse=True)
def _forget_cached_metric_definitions():
    """
    Start every test with an empty metric-definitions cache.

    The cache is keyed by resource id and lives for the life of the process,
    which is right in production -- what a VM publishes changes only when
    somebody installs the diagnostics agent -- and wrong in a suite where
    every test reuses the same handful of fake resource ids. Without this, a
    test that stubs a rich catalogue silently supplies it to the next test
    that expects an empty one, and the failure appears in whichever test
    happens to run second.
    """
    azure_metrics.clear_definitions_cache()
    yield
    azure_metrics.clear_definitions_cache()


@pytest.fixture(autouse=True)
def _forget_cached_responses():
    """Each test computes its own answer rather than reading the last test's."""
    from services import response_cache
    response_cache.clear_memory()
    yield
    response_cache.clear_memory()


@pytest.fixture(autouse=True)
def _forget_workspace_settings():
    """Workspace connections and the home-workspace answer are cached per process."""
    from services import workspace_config
    workspace_config.forget()
    yield
    workspace_config.forget()
