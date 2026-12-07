"""Tests for the ``--cov-passed-only`` option."""

import platform
from pathlib import Path

import coverage
import pytest

# A module with distinct functions so that the surviving covered lines show
# which tests contributed to the final coverage data.
PASSED_ONLY_APP = """def good_func():
    a = 1
    if a:
        b = 2
    else:
        b = 3
    return b

def bad_func():
    c = 10
    return c

def fixture_setup_func():
    d = 20
    return d

def fixture_teardown_func():
    e = 30
    return e

def crash_only_func():
    f = 40
    return f
"""

PASSED_ONLY_TESTS = """
import pytest
import passed_only_app as app


def test_good():
    app.good_func()


def test_bad():
    app.bad_func()
    assert False


@pytest.fixture
def failing_setup():
    app.fixture_setup_func()
    raise RuntimeError('setup boom')


@pytest.fixture
def failing_teardown():
    yield
    app.fixture_teardown_func()
    raise RuntimeError('teardown boom')


def test_failing_setup(failing_setup):
    app.good_func()


def test_failing_teardown(failing_teardown):
    app.good_func()
"""

XFAIL_TESTS = """
import pytest
import passed_only_app as app


@pytest.mark.xfail
def test_xfail():
    app.bad_func()
    assert False


@pytest.mark.xfail(strict=False)
def test_xpass():
    app.bad_func()
    assert True


def test_normal():
    app.good_func()
"""


def _make_project(testdir, tests=PASSED_ONLY_TESTS, app=PASSED_ONLY_APP):
    testdir.makepyfile(passed_only_app=app)
    script = testdir.makepyfile(test_passed_only=tests)
    return script


def _read_coverage(testdir):
    data_file = str(testdir.tmpdir.join('.coverage'))
    data = coverage.CoverageData(data_file)
    data.read()
    measured = {Path(name).name: data.lines(name) or [] for name in data.measured_files()}
    return data, measured


dist_params = pytest.mark.parametrize(
    'extra_opts',
    [
        [],
        pytest.param(['-n', '2', '--dist=load'], marks=pytest.mark.skipif('sys.platform == "win32"')),
        pytest.param(['-n', '2', '--dist=each'], marks=pytest.mark.skipif('sys.platform == "win32"')),
    ],
    ids=['serial', 'xdist-load', 'xdist-each'],
)


# ---------------------------------------------------------------------------
# Usage validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    'options',
    [
        ['--cov-passed-only'],
        ['--cov-passed-only', '--no-cov', '--cov=passed_only_app'],
        ['--cov-passed-only', '--cov=passed_only_app', '--cov-append'],
        ['--cov-passed-only', '--cov=passed_only_app', '--no-cov-on-fail'],
        ['--cov-passed-only', '--cov=passed_only_app', '--cov-context=test'],
        ['--cov-passed-only', '--cov=passed_only_app', '--collect-only'],
    ],
    ids=['no-cov', 'no-cov-flag', 'cov-append', 'no-cov-on-fail', 'cov-context', 'collect-only'],
)
def test_passed_only_usage_errors(testdir, options):
    _make_project(testdir)
    result = testdir.runpytest(*options, 'test_passed_only.py')
    assert result.ret == 4
    assert '--cov-passed-only' in result.stderr.str()


def test_passed_only_requires_cov_when_cov_comes_first(testdir):
    _make_project(testdir)
    result = testdir.runpytest('--cov=passed_only_app', '--cov-passed-only', '--collect-only', 'test_passed_only.py')
    assert result.ret == 4


def test_passed_only_off_is_unchanged(testdir):
    # Without the flag, a failing test still contributes coverage.
    _make_project(testdir)
    result = testdir.runpytest(
        '--cov=passed_only_app',
        '--cov-report=term-missing',
        'test_passed_only.py',
    )
    assert result.ret != 0
    result.stdout.fnmatch_lines(['*passed_only_app.py*'])
    _, measured = _read_coverage(testdir)
    # bad_func lines (12-13) are covered even though the test failed.
    assert set(measured['passed_only_app.py']) >= {10, 11}


# ---------------------------------------------------------------------------
# Core filtering behaviour
# ---------------------------------------------------------------------------


@dist_params
def test_passed_only_excludes_failing_test_coverage(testdir, extra_opts):
    _make_project(testdir)
    result = testdir.runpytest(
        *extra_opts,
        '--cov=passed_only_app',
        '--cov-branch',
        '--cov-report=term-missing',
        '--cov-passed-only',
        'test_passed_only.py',
    )
    # The failing/erroring tests still drive pytest's exit status.
    assert result.ret != 0
    _, measured = _read_coverage(testdir)
    lines = set(measured['passed_only_app.py'])
    # good_func body is covered by the fully passing test_good.
    assert {2, 3, 4, 7} <= lines
    # bad_func is only exercised by the failing test -> excluded.
    assert not ({10, 11} & lines)
    # setup/teardown-failing fixtures' functions are excluded.
    assert not ({14, 15, 18, 19} & lines)


@dist_params
def test_passed_only_line_coverage(testdir, extra_opts):
    _make_project(testdir)
    result = testdir.runpytest(
        *extra_opts,
        '--cov=passed_only_app',
        '--cov-report=term-missing',
        '--cov-passed-only',
        'test_passed_only.py',
    )
    assert result.ret != 0
    data, measured = _read_coverage(testdir)
    assert not data.has_arcs()
    assert set(measured['passed_only_app.py']) == {2, 3, 4, 7}


@dist_params
def test_passed_only_branch_coverage(testdir, extra_opts):
    _make_project(testdir)
    result = testdir.runpytest(
        *extra_opts,
        '--cov=passed_only_app',
        '--cov-branch',
        '--cov-report=term-missing',
        '--cov-passed-only',
        'test_passed_only.py',
    )
    assert result.ret != 0
    data, _measured = _read_coverage(testdir)
    assert data.has_arcs()
    app_file = next(name for name in data.measured_files() if Path(name).name == 'passed_only_app.py')
    arcs = data.arcs(app_file)
    # Only arcs inside good_func survive; nothing from bad_func (lines 9-11).
    assert all(not (src in (9, 10, 11) or dst in (9, 10, 11)) for src, dst in arcs)


@dist_params
def test_passed_only_xfail_and_xpass_excluded(testdir, extra_opts):
    _make_project(testdir, tests=XFAIL_TESTS)
    result = testdir.runpytest(
        *extra_opts,
        '--cov=passed_only_app',
        '--cov-report=term-missing',
        '--cov-passed-only',
        'test_passed_only.py',
    )
    assert result.ret == 0
    _, measured = _read_coverage(testdir)
    lines = set(measured['passed_only_app.py'])
    # bad_func only reached from xfail/xpass tests -> must not count.
    assert not ({10, 11} & lines)
    assert {2, 3, 4, 7} <= lines


# ---------------------------------------------------------------------------
# Fail-under and empty-result behaviour
# ---------------------------------------------------------------------------


ALL_FAILING_TESTS = """
import passed_only_app as app


def test_fails():
    app.bad_func()
    assert False
"""


@dist_params
def test_passed_only_no_qualified_coverage_zero_threshold(testdir, extra_opts):
    _make_project(testdir, tests=ALL_FAILING_TESTS)
    result = testdir.runpytest(
        *extra_opts,
        '--cov=passed_only_app',
        '--cov-report=',
        '--cov-passed-only',
        '--cov-fail-under=0',
        'test_passed_only.py',
    )
    # The failing test still fails the session, but the 0% threshold passes.
    assert result.ret != 0
    assert 'Coverage failure' not in result.stdout.str()
    _, measured = _read_coverage(testdir)
    assert measured['passed_only_app.py'] == []


@dist_params
def test_passed_only_no_qualified_coverage_threshold_fails(testdir, extra_opts):
    _make_project(testdir, tests=ALL_FAILING_TESTS)
    result = testdir.runpytest(
        *extra_opts,
        '--cov=passed_only_app',
        '--cov-report=',
        '--cov-passed-only',
        '--cov-fail-under=80',
        'test_passed_only.py',
    )
    result.stdout.fnmatch_lines(['*Coverage failure: total of 0 is less than fail-under=80*'])


@dist_params
def test_passed_only_no_xml_when_no_qualified_coverage(testdir, extra_opts):
    _make_project(testdir, tests=ALL_FAILING_TESTS)
    xml = testdir.tmpdir.join('cov.xml')
    result = testdir.runpytest(
        *extra_opts,
        '--cov=passed_only_app',
        '--cov-report=xml:cov.xml',
        '--cov-passed-only',
        'test_passed_only.py',
    )
    assert result.ret != 0
    assert not xml.check()


def test_passed_only_does_not_overwrite_existing_xml(testdir):
    _make_project(testdir, tests=ALL_FAILING_TESTS)
    xml = testdir.tmpdir.join('cov.xml')
    xml.write('PREEXISTING')
    testdir.runpytest(
        '--cov=passed_only_app',
        '--cov-report=xml:cov.xml',
        '--cov-passed-only',
        'test_passed_only.py',
    )
    assert xml.read() == 'PREEXISTING'


# ---------------------------------------------------------------------------
# xdist-specific behaviour
# ---------------------------------------------------------------------------


@pytest.mark.skipif('sys.platform == "win32"')
def test_passed_only_each_mode_judges_workers_independently(testdir):
    # In each mode every worker runs every test. A failure on one worker must
    # not be masked by a pass on another: the coverage is the union of each
    # worker's independently qualified runs.
    _make_project(testdir)
    result = testdir.runpytest(
        '-n',
        '2',
        '--dist=each',
        '--cov=passed_only_app',
        '--cov-branch',
        '--cov-report=term-missing',
        '--cov-passed-only',
        'test_passed_only.py',
    )
    assert result.ret != 0
    _, measured = _read_coverage(testdir)
    lines = set(measured['passed_only_app.py'])
    # good_func passes on both workers and contributes once (union).
    assert {2, 3, 4, 7} <= lines
    assert not ({10, 11} & lines)


@pytest.mark.skipif('sys.platform == "win32"')
def test_passed_only_non_collocated_workers(testdir):
    # Workers run in separate working directories and ship their coverage
    # data back over the wire. Filtering must happen before that payload is
    # serialised, not only when combining files on disk.
    script = _make_project(testdir)
    dir1 = testdir.mkdir('dir1')
    dir2 = testdir.mkdir('dir2')
    testdir.tmpdir.join('.coveragerc').write(
        """
[paths]
source =
    .
    dir1
    dir2
"""
    )
    result = testdir.runpytest(
        '--cov=passed_only_app',
        '--cov-branch',
        '--cov-report=term-missing',
        '--cov-passed-only',
        '--dist=load',
        f'--tx=popen//chdir={dir1}',
        f'--tx=popen//chdir={dir2}',
        f'--rsyncdir={script.basename}',
        '--rsyncdir=passed_only_app.py',
        '--rsyncdir=.coveragerc',
        '--max-worker-restart=0',
        '-s',
        script,
    )
    assert result.ret != 0
    _, measured = _read_coverage(testdir)
    lines = set(measured['passed_only_app.py'])
    assert {2, 3, 4, 7} <= lines
    # bad_func is only reached by the failing test and must be excluded even
    # though its data travelled through the workeroutput channel.
    assert not ({10, 11} & lines)


CRASH_TESTS = """
import os
import passed_only_app as app


def test_passes():
    app.good_func()


def test_other_passes():
    app.good_func()


import pytest


@pytest.mark.parametrize('i', range(40))
def test_crash(i):
    if i == 20:
        # Only the crashing run ever reaches this function, and that run
        # never reports three passing phases.
        app.crash_only_func()
        os._exit(1)
    app.bad_func()
"""


@pytest.mark.skipif(
    platform.system() == 'Windows' or platform.python_implementation() == 'PyPy',
    reason='hard worker crash via os._exit is only tested on POSIX CPython',
)
def test_passed_only_worker_crash_keeps_qualified_tests(testdir):
    _make_project(testdir, tests=CRASH_TESTS)
    result = testdir.runpytest(
        '-n',
        '2',
        '--dist=load',
        '--max-worker-restart=0',
        '--cov=passed_only_app',
        '--cov-branch',
        '--cov-report=term-missing',
        '--cov-passed-only',
        'test_passed_only.py',
    )
    assert result.ret != 0
    _, measured = _read_coverage(testdir)
    lines = set(measured['passed_only_app.py'])
    # Fully qualified tests that completed before the crash still count.
    assert {2, 3, 4, 7} <= lines
    # The many test_crash runs that fully passed keep their bad_func lines.
    assert {10, 11} <= lines
    # crash_only_func is only reached by the run that died hard and never
    # reported three phases, so its lines must not survive.
    assert not ({22, 23} & lines)
