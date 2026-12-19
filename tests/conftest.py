"""Keep unittest subtest diagnostics transportable between pytest-xdist workers."""

from collections.abc import Generator
from typing import Any

import execnet
import pytest


@pytest.hookimpl(wrapper=True)
def pytest_report_to_serializable() -> Generator[None, dict[str, Any] | None, dict[str, Any] | None]:
    # pytest 9.0.2 forwards arbitrary subTest parameters, including Paths and
    # callbacks. Only change their diagnostic representation on the wire.
    data = yield
    if data and "_subtest.context" in data:
        params = data["_subtest.context"]["kwargs"]
        for name, value in params.items():
            try:
                execnet.dumps(value)
            except execnet.DumpError:
                params[name] = repr(value)
    return data
