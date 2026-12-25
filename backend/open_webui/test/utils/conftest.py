import pytest


@pytest.fixture
def anyio_backend():
    """Async tests are marked @pytest.mark.anyio and run on asyncio.

    The image ships anyio's pytest plugin but not pytest-asyncio, so tests
    marked @pytest.mark.asyncio are reported as failures without running.
    """
    return 'asyncio'
