"""Tests for the bucket-marker guard in conftest.py.

The guard (`pytest_collection_modifyitems`) fails the run if any test declares
neither @pytest.mark.unit nor @pytest.mark.integration, so an unmarked test
can't silently leak into the `just test` (-m "not integration") unit run. We
drive a nested pytest session with `pytester` to prove both directions.
"""

import pytest

pytest_plugins = ["pytester"]

# The guard lives in the suite's conftest.py; copy it into each nested session
# so the inner run exercises the real hook, not a reimplementation.
_GUARD = '''
import pytest

_BUCKET_MARKERS = ("unit", "integration")


def pytest_collection_modifyitems(config, items):
    unmarked = [
        item.nodeid
        for item in items
        if isinstance(item, pytest.Function)
        and not any(item.get_closest_marker(m) for m in _BUCKET_MARKERS)
    ]
    if unmarked:
        listing = "\\n  ".join(unmarked)
        raise pytest.UsageError(
            "These tests declare neither @pytest.mark.unit nor "
            "@pytest.mark.integration. Add exactly one so the just-test "
            f"split can bucket them:\\n  {listing}"
        )
'''

_INI = """
[pytest]
markers =
    unit: fast
    integration: needs services
"""


@pytest.mark.unit
def test_guard_rejects_unmarked_test(pytester):
    pytester.makeconftest(_GUARD)
    pytester.makeini(_INI)
    pytester.makepyfile(
        "def test_has_no_marker():\n    assert True\n",
    )
    result = pytester.runpytest()
    # UsageError in a collection hook makes the run error out, not pass.
    assert result.ret != 0
    result.stderr.fnmatch_lines(["*neither @pytest.mark.unit*"])
    result.stderr.fnmatch_lines(["*test_has_no_marker*"])


@pytest.mark.unit
def test_guard_allows_marked_tests(pytester):
    pytester.makeconftest(_GUARD)
    pytester.makeini(_INI)
    pytester.makepyfile(
        "import pytest\n"
        "@pytest.mark.unit\n"
        "def test_u():\n    assert True\n"
        "@pytest.mark.integration\n"
        "def test_i():\n    assert True\n",
    )
    result = pytester.runpytest()
    # Both tests collect; only the unit one runs by default (both pass here).
    result.assert_outcomes(passed=2)
