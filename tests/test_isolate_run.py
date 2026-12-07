"""Tests for the ``--cov-isolate-run`` option."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import coverage
import pytest

# A module with two branchy functions so that each run's coverage data is
# distinguishable by which function bodies (and arcs) were measured.
APP = """def func_a():
    a = 1
    if a:
        b = 2
    else:
        b = 3
    return b


def func_b():
    c = 10
    if c > 5:
        d = 11
    else:
        d = 12
    return d
"""

TEST_A = """import iso_app

def test_a():
    assert iso_app.func_a() == 2
"""

TEST_B = """import iso_app

def test_b():
    assert iso_app.func_b() == 11
"""

# func_a body lines / func_b body lines (see APP above).
FUNC_A_LINES = {1, 2, 3, 4, 7, 10}
FUNC_B_LINES = {1, 10, 11, 12, 13, 16}

COVERAGERC = """[json]
show_contexts = true
"""

# Watches the shared COVERAGE_FILE from inside the run: it must keep its
# previous contents (or absence) until this run delivers its own data.
WATCHER_TEST = """
from pathlib import Path
import iso_app

SHARED = Path(@SHARED@)
EXPECTED = @EXPECTED@


def test_shared_untouched_mid_run():
    assert iso_app.func_b() == 11
    if EXPECTED is None:
        assert not SHARED.exists()
    else:
        assert SHARED.read_bytes() == EXPECTED
"""

SLOW_TEST = """
import time
from pathlib import Path
import iso_app


def test_slow():
    Path(@FLAG@).write_text('go')
    time.sleep(60)
    assert iso_app.func_a() == 2
"""

FOREIGN_MOD = """def foreign_func():
    return 99
"""

dist_params = pytest.mark.parametrize(
    'extra_opts',
    [
        [],
        pytest.param(['-n', '2', '--dist=load'], marks=pytest.mark.skipif('sys.platform == "win32"')),
        pytest.param(['-n', '2', '--dist=each'], marks=pytest.mark.skipif('sys.platform == "win32"')),
    ],
    ids=['serial', 'xdist-load', 'xdist-each'],
)


def _make_project(testdir):
    testdir.makepyfile(iso_app=APP, test_iso_a=TEST_A, test_iso_b=TEST_B)


def _shared_path(testdir):
    return Path(str(testdir.tmpdir)) / '.coverage'


def _set_cov_file(testdir, monkeypatch):
    shared = _shared_path(testdir)
    monkeypatch.setenv('COVERAGE_FILE', str(shared))
    return shared


def _read_lines(path):
    data = coverage.CoverageData(str(path))
    data.read()
    return data, {Path(name).name: set(data.lines(name) or []) for name in data.measured_files()}


def _isolate_leftovers(testdir):
    return sorted(Path(str(testdir.tmpdir)).glob('.coverage.isolate-*'))


# ---------------------------------------------------------------------------
# Usage validation (exit status 4, shared data untouched)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    'extra',
    [
        ['--cov-append'],
        ['--no-cov'],
        ['--no-cov-on-fail'],
        ['--cov-passed-only'],
    ],
    ids=['cov-append', 'no-cov', 'no-cov-on-fail', 'cov-passed-only'],
)
def test_isolate_run_option_combination_errors(testdir, monkeypatch, extra):
    _make_project(testdir)
    shared = _set_cov_file(testdir, monkeypatch)
    shared.write_text('SENTINEL')
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', *extra, 'test_iso_a.py')
    assert result.ret == 4
    assert '--cov-isolate-run' in result.stderr.str()
    assert shared.read_text() == 'SENTINEL'


def test_isolate_run_requires_cov(testdir, monkeypatch):
    _make_project(testdir)
    shared = _set_cov_file(testdir, monkeypatch)
    shared.write_text('SENTINEL')
    result = testdir.runpytest('--cov-isolate-run', 'test_iso_a.py')
    assert result.ret == 4
    assert '--cov-isolate-run' in result.stderr.str()
    assert shared.read_text() == 'SENTINEL'


def test_isolate_run_requires_coverage_file_env(testdir, monkeypatch):
    _make_project(testdir)
    monkeypatch.delenv('COVERAGE_FILE', raising=False)
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_a.py')
    assert result.ret == 4
    assert '--cov-isolate-run' in result.stderr.str()
    assert not _shared_path(testdir).exists()


def test_isolate_run_requires_absolute_path(testdir, monkeypatch):
    _make_project(testdir)
    monkeypatch.setenv('COVERAGE_FILE', 'relative/.coverage')
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_a.py')
    assert result.ret == 4
    assert '--cov-isolate-run' in result.stderr.str()


def test_isolate_run_requires_existing_parent(testdir, monkeypatch):
    _make_project(testdir)
    monkeypatch.setenv('COVERAGE_FILE', str(_shared_path(testdir).parent / 'missing-dir' / '.coverage'))
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_a.py')
    assert result.ret == 4
    assert '--cov-isolate-run' in result.stderr.str()


def test_isolate_run_rejects_non_regular_target(testdir, monkeypatch):
    _make_project(testdir)
    monkeypatch.setenv('COVERAGE_FILE', str(testdir.tmpdir))
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_a.py')
    assert result.ret == 4
    assert '--cov-isolate-run' in result.stderr.str()


# ---------------------------------------------------------------------------
# Delivery semantics
# ---------------------------------------------------------------------------


@dist_params
def test_isolate_run_delivers_own_data(testdir, monkeypatch, extra_opts):
    _make_project(testdir)
    shared = _set_cov_file(testdir, monkeypatch)
    result = testdir.runpytest(
        *extra_opts,
        '--cov=iso_app',
        '--cov-isolate-run',
        '--cov-branch',
        '--cov-context=test',
        'test_iso_a.py',
        'test_iso_b.py',
    )
    assert result.ret == 0
    data, measured = _read_lines(shared)
    assert measured['iso_app.py'] == FUNC_A_LINES | FUNC_B_LINES
    assert data.has_arcs()
    app_file = next(name for name in data.measured_files() if Path(name).name == 'iso_app.py')
    contexts = {context for contexts in data.contexts_by_lineno(app_file).values() for context in contexts}
    assert contexts <= {'', 'test_iso_a.py::test_a|run', 'test_iso_b.py::test_b|run'}
    assert _isolate_leftovers(testdir) == []


def test_isolate_run_replaces_previous_delivery(testdir, monkeypatch):
    _make_project(testdir)
    shared = _set_cov_file(testdir, monkeypatch)
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_a.py')
    assert result.ret == 0
    _, measured = _read_lines(shared)
    assert measured['iso_app.py'] == FUNC_A_LINES

    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_b.py')
    assert result.ret == 0
    _, measured = _read_lines(shared)
    # The later delivery replaces the earlier one wholesale.
    assert measured['iso_app.py'] == FUNC_B_LINES


def test_isolate_run_keeps_previous_data_until_delivery(testdir, monkeypatch):
    _make_project(testdir)
    shared = _set_cov_file(testdir, monkeypatch)
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_a.py')
    assert result.ret == 0
    previous = shared.read_bytes()

    watcher = WATCHER_TEST.replace('@SHARED@', repr(str(shared))).replace('@EXPECTED@', repr(previous))
    testdir.makepyfile(test_watcher=watcher)
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_watcher.py')
    assert result.ret == 0
    # After the run the shared file holds the new run's data instead.
    _, measured = _read_lines(shared)
    assert measured['iso_app.py'] == FUNC_B_LINES


def test_isolate_run_absent_file_stays_absent_until_delivery(testdir, monkeypatch):
    _make_project(testdir)
    shared = _set_cov_file(testdir, monkeypatch)
    assert not shared.exists()
    watcher = WATCHER_TEST.replace('@SHARED@', repr(str(shared))).replace('@EXPECTED@', 'None')
    testdir.makepyfile(test_watcher=watcher)
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_watcher.py')
    assert result.ret == 0
    _, measured = _read_lines(shared)
    assert measured['iso_app.py'] == FUNC_B_LINES


def test_isolate_run_fail_under_still_delivers(testdir, monkeypatch):
    _make_project(testdir)
    shared = _set_cov_file(testdir, monkeypatch)
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', '--cov-fail-under=100', 'test_iso_a.py')
    assert result.ret == 1
    result.stdout.fnmatch_lines(['*Required test coverage of 100% not reached*'])
    _, measured = _read_lines(shared)
    assert measured['iso_app.py'] == FUNC_A_LINES


def test_isolate_run_test_failure_still_delivers(testdir, monkeypatch):
    _make_project(testdir)
    testdir.makepyfile(
        test_iso_fail="""
import iso_app


def test_bad():
    iso_app.func_a()
    assert False
"""
    )
    shared = _set_cov_file(testdir, monkeypatch)
    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_fail.py')
    assert result.ret == 1
    _, measured = _read_lines(shared)
    assert measured['iso_app.py'] == FUNC_A_LINES


def test_isolate_run_off_uses_coverage_file_directly(testdir, monkeypatch):
    # Without --cov-isolate-run the historical behaviour is unchanged: the
    # shared data file is erased and rewritten in place.
    _make_project(testdir)
    shared = _set_cov_file(testdir, monkeypatch)
    shared.write_text('SENTINEL')
    result = testdir.runpytest('--cov=iso_app', 'test_iso_a.py')
    assert result.ret == 0
    assert shared.read_bytes() != b'SENTINEL'
    _, measured = _read_lines(shared)
    assert measured['iso_app.py'] == FUNC_A_LINES
    assert _isolate_leftovers(testdir) == []


# ---------------------------------------------------------------------------
# Concurrent invocations
# ---------------------------------------------------------------------------


def _popen_pytest(testdir, shared, args):
    env = dict(os.environ)
    env['COVERAGE_FILE'] = str(shared)
    env.pop('PYTEST_COV_ISOLATE_RUN', None)
    return subprocess.Popen(  # noqa: S603
        [sys.executable, '-mpytest', *args],
        cwd=str(testdir.tmpdir),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


@dist_params
def test_isolate_run_concurrent_invocations(testdir, extra_opts):
    _make_project(testdir)
    testdir.tmpdir.join('.coveragerc').write(COVERAGERC)
    # Run A finishes last, so its data must be the final shared content.
    testdir.makepyfile(
        test_slow_a="""
import time
import iso_app


def test_a():
    time.sleep(5)
    assert iso_app.func_a() == 2
""",
        test_fast_b="""
import time
import iso_app


def test_b():
    time.sleep(1)
    assert iso_app.func_b() == 11
""",
    )
    shared = _shared_path(testdir)
    json_a = Path(str(testdir.tmpdir)) / 'report_a.json'
    json_b = Path(str(testdir.tmpdir)) / 'report_b.json'
    common = [*extra_opts, '--cov=iso_app', '--cov-isolate-run', '--cov-branch', '--cov-context=test']
    proc_a = _popen_pytest(testdir, shared, [*common, f'--cov-report=json:{json_a}', 'test_slow_a.py'])
    proc_b = _popen_pytest(testdir, shared, [*common, f'--cov-report=json:{json_b}', 'test_fast_b.py'])
    out_b, _ = proc_b.communicate()
    out_a, _ = proc_a.communicate()
    assert proc_b.returncode == 0, out_b
    assert proc_a.returncode == 0, out_a

    # Each invocation's JSON report comes from its own data, regardless of
    # what the other invocation already delivered to the shared path.
    report_a = json.loads(json_a.read_text())
    report_b = json.loads(json_b.read_text())
    file_a = report_a['files']['iso_app.py']
    file_b = report_b['files']['iso_app.py']
    assert set(file_a['missing_lines']) == {6, 11, 12, 13, 15, 16}
    assert set(file_b['missing_lines']) == {2, 3, 4, 6, 7, 15}
    contexts_a = {ctx for contexts in file_a.get('contexts', {}).values() for ctx in contexts}
    contexts_b = {ctx for contexts in file_b.get('contexts', {}).values() for ctx in contexts}
    assert not any('test_fast_b' in ctx for ctx in contexts_a)
    assert not any('test_slow_a' in ctx for ctx in contexts_b)
    assert any('test_slow_a' in ctx for ctx in contexts_a)
    assert any('test_fast_b' in ctx for ctx in contexts_b)

    # The later delivery (run A) replaces the earlier one.
    data, measured = _read_lines(shared)
    assert measured['iso_app.py'] == FUNC_A_LINES
    assert data.has_arcs()
    assert _isolate_leftovers(testdir) == []


# ---------------------------------------------------------------------------
# Aborted runs and stale data
# ---------------------------------------------------------------------------


def test_isolate_run_kill_mid_run_leaves_shared_file_untouched(testdir):
    _make_project(testdir)
    shared = _shared_path(testdir)
    shared.write_text('SENTINEL')
    flag = Path(str(testdir.tmpdir)) / 'started.flag'
    testdir.makepyfile(test_slow=SLOW_TEST.replace('@FLAG@', repr(str(flag))))
    proc = _popen_pytest(testdir, shared, ['--cov=iso_app', '--cov-isolate-run', 'test_slow.py'])
    try:
        for _ in range(150):
            if flag.exists():
                break
            time.sleep(0.2)
        else:
            raise AssertionError('timed out waiting for the test run to start')
        time.sleep(1)
    finally:
        proc.kill()
        proc.communicate()
    # The shared file was not modified by the killed invocation.
    assert shared.read_text() == 'SENTINEL'

    # A later invocation delivers its own data and does not pick up anything
    # the killed run may have left behind.
    result_shared = _shared_path(testdir)
    proc = _popen_pytest(testdir, result_shared, ['--cov=iso_app', '--cov-isolate-run', 'test_iso_b.py'])
    out, _ = proc.communicate()
    assert proc.returncode == 0, out
    _, measured = _read_lines(result_shared)
    assert measured['iso_app.py'] == FUNC_B_LINES


def test_isolate_run_ignores_and_keeps_stale_shards(testdir, monkeypatch):
    _make_project(testdir)
    testdir.makepyfile(foreign_mod=FOREIGN_MOD)
    shared = _set_cov_file(testdir, monkeypatch)
    stale = shared.parent / (shared.name + '.isolate-99999-deadbeef0000.foreign')
    make_shard = (
        'import coverage\n'
        f'c = coverage.Coverage(data_file={str(stale)!r})\n'
        'c.start()\n'
        'import foreign_mod\n'
        'foreign_mod.foreign_func()\n'
        'c.stop()\n'
        'c.save()\n'
    )
    subprocess.run([sys.executable, '-c', make_shard], cwd=str(testdir.tmpdir), check=True)  # noqa: S603
    assert stale.exists()

    result = testdir.runpytest('--cov=iso_app', '--cov-isolate-run', 'test_iso_b.py')
    assert result.ret == 0
    _, measured = _read_lines(shared)
    # The stale shard was not combined into this run's data ...
    assert set(measured) == {'iso_app.py'}
    assert measured['iso_app.py'] == FUNC_B_LINES
    # ... and it was not deleted either: it may belong to a running invocation.
    assert stale.exists()
