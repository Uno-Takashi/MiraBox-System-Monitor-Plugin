"""Why a reading is missing: the errors and the captions a control shows for them."""

import pytest

from system_monitor.domain.errors import MonitorError, NoAccess, NotAvailable, NotFound, SourceOffline, UnsafeRequest


@pytest.mark.parametrize(
    "error, caption",
    [
        (MonitorError, "ERROR"),
        (NotAvailable, "NO SENSOR"),
        (NoAccess, "NO ACCESS"),
        (NotFound, "NOT FOUND"),
        (SourceOffline, "OFFLINE"),
        (UnsafeRequest, "REFUSED"),
    ],
)
def test_each_error_has_its_caption(error, caption):
    e = error("why")
    assert isinstance(e, MonitorError) and isinstance(e, Exception)
    assert e.caption == error.caption == caption and str(e) == "why"
