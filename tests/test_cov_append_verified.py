"""Tests for the ``--cov-append-verified`` option.

The option accumulates coverage across batches that run in the same directory,
but only carries over previous records whose source bytes, measurement type
and recorded lines/branches are proven against the state written by the last
successful save.
"""

import json
import shutil
from pathlib import Path

import coverage
import pytest

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

# Two modules so per-file verification can be observed independently:
# ``keepmod`` is unchanged between batches and is not exercised by batch 2,
# while ``changemod`` is edited between batches and exercised again.
KEEPMOD_V1 = """\
def keep_func():
    a = 1
    return a
"""

CHANGEMOD_V1 = """\
def change_func():
    x = 1
    if x:
        y = 2
    else:
        y = 3
    return y
"""

CHANGEMOD_V2 = """\
# version 2: one header line was added, shifting every line by one
def change_func():
    z = 9
    x = 1
    if x:
        y = 2
    else:
        y = 3
    return y
"""

BATCH1_TESTS = """\
import keepmod
import changemod


def test_keep():
    keepmod.keep_func()


def test_change():
    changemod.change_func()
"""

BATCH2_CHANGE_ONLY_TESTS = """\
import changemod


def test_change_v2():
    changemod.change_func()
"""

# Single module used by the accumulation tests.
ALPHABETA_APP = """\
def alpha():
    a = 1
    return a


def beta():
    b = 2
    return b
"""

BATCH_ALPHA_TESTS = """\
import alphabeta_app as app


def test_alpha():
    assert app.alpha() == 1
"""

BATCH_BETA_TESTS = """\
import alphabeta_app as app


def test_beta():
    assert app.beta() == 2
"""

# App with a branch so arc accumulation can be checked.
BRANCH_APP = """\
def branch_func(x):
    if x:
        return 1
    return 2
"""

BRANCH_TRUE_TESTS = """\
import branch_app as app


def test_true():
    assert app.branch_func(1) == 1
"""

BRANCH_FALSE_TESTS = """\
import branch_app as app


def test_false():
    assert app.branch_func(0) == 2
"""

# App used by the tombstone / swap-back test.
TOMB_APP_V1 = """\
def old_only():
    a = 11
    return a


def shared():
    b = 22
    return b
"""

TOMB_APP_V2 = """\
# version 2 header shifts the old function by one line
def old_only():
    a = 11
    return a


def shared():
    b = 22
    return b
"""

TOMB_BATCH1_TESTS = """\
import tomb_app as app


def test_old_only():
    assert app.old_only() == 11
"""

TOMB_BATCH2_TESTS = """\
import tomb_app as app


def test_shared_v2():
    assert app.shared() == 22
"""

TOMB_BATCH3_TESTS = """\
import tomb_app as app


def test_shared_v1_restored():
    assert app.shared() == 22
"""

dist_params = pytest.mark.parametrize(
    'extra_opts',
    [
        [],
        pytest.param(['-n', '2'], marks=pytest.mark.skipif('sys.platform == "win32"')),
    ],
    ids=['serial', 'xdist-n2'],
)


def _project(testdir, files=None, tests=None):
    """Create the standard two-module project plus the given test files."""
    testdir.makepyfile(keepmod=KEEPMOD_V1)
    testdir.makepyfile(changemod=CHANGEMOD_V1)
    for name, content in (files or {}).items():
        testdir.makepyfile(**{name: content})
    for name, content in (tests or {}).items():
        testdir.makepyfile(**{name: content})


def _coverage_path(testdir, name='.coverage'):
    return Path(str(testdir.tmpdir.join(name)))


def _read_data(testdir, name='.coverage'):
    data = coverage.CoverageData(str(_coverage_path(testdir, name)))
    data.read()
    return data


def _file_records(testdir, basename, name='.coverage'):
    data = _read_data(testdir, name)
    path = next(n for n in data.measured_files() if Path(n).name == basename)
    return data, path, set(data.lines(path) or []), set(data.arcs(path) or [])


def _state(testdir):
    path = _coverage_path(testdir, '.coverage-append-verified-state.json')
    return json.loads(path.read_text(encoding='utf-8'))


def _write_file(testdir, basename, content):
    testdir.tmpdir.join(basename).write(content)


def _copy_file(testdir, src_name, dst_name):
    shutil.copyfile(str(_coverage_path(testdir, src_name)), str(_coverage_path(testdir, dst_name)))


# ---------------------------------------------------------------------------
# Usage validation: every bad combination exits with status 4
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    'options',
    [
        ['--cov-append-verified'],
        ['--cov-append-verified', '--no-cov', '--cov=avapp'],
        ['--cov=avapp', '--cov-append-verified', '--no-cov'],
        ['--cov=avapp', '--cov-append-verified', '--collect-only'],
        ['--cov=avapp', '--cov-append-verified', '--cov-context=test'],
        ['--cov=avapp', '--cov-append-verified', '--cov-passed-only'],
        ['--cov=avapp', '--cov-append-verified', '--cov-append'],
    ],
    ids=[
        'no-cov-source',
        'no-cov-flag-before',
        'no-cov-flag-after',
        'collect-only',
        'cov-context',
        'cov-passed-only',
        'cov-append',
    ],
)
def test_append_verified_usage_errors(testdir, options):
    _project(testdir)
    result = testdir.runpytest(*options, 'keepmod.py')
    assert result.ret == 4, result.stdout.str() + result.stderr.str()
    assert '--cov-append-verified' in result.stderr.str()


def test_append_verified_requires_cov_even_when_flag_first(testdir):
    _project(testdir)
    result = testdir.runpytest('--cov-append-verified', '--collect-only', 'keepmod.py')
    assert result.ret == 4
    assert '--cov-append-verified' in result.stderr.str()


def test_append_verified_alone_without_cov_is_usage_error(testdir):
    _project(testdir, tests={'test_smoke': BATCH_ALPHA_TESTS})
    result = testdir.runpytest('--cov-append-verified', 'test_smoke.py')
    assert result.ret == 4


# ---------------------------------------------------------------------------
# Core accumulation across batches, serial and local -n 2
# ---------------------------------------------------------------------------


@dist_params
def test_append_verified_merges_unchanged_batches(testdir, extra_opts):
    testdir.makepyfile(alphabeta_app=ALPHABETA_APP)
    testdir.makepyfile(test_batch_alpha=BATCH_ALPHA_TESTS)
    testdir.makepyfile(test_batch_beta=BATCH_BETA_TESTS)

    batch1 = testdir.runpytest(
        *extra_opts,
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=term-missing',
        'test_batch_alpha.py',
    )
    assert batch1.ret == 0, batch1.stdout.str() + batch1.stderr.str()
    _, _, lines1, _ = _file_records(testdir, 'alphabeta_app.py')
    # alpha body lines are 2-3; the beta body (lines 7-8) is not measured yet
    # (the beta `def` at line 6 is executed at import time).
    assert {2, 3} <= lines1
    assert not ({7, 8} & lines1)

    batch2 = testdir.runpytest(
        *extra_opts,
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=term-missing',
        'test_batch_beta.py',
    )
    assert batch2.ret == 0, batch2.stdout.str() + batch2.stderr.str()

    data, _, lines, _ = _file_records(testdir, 'alphabeta_app.py')
    # Union of both batches' records survives in the single canonical .coverage.
    assert lines == {1, 2, 3, 6, 7, 8}, lines
    assert not data.has_arcs()
    state = _state(testdir)
    key = next(k for k in state['files'] if k.endswith('alphabeta_app.py'))
    assert state['files'][key]['mode'] == 'line'
    assert state['tombstones'] == {}
    # The terminal report is computed from the merged data: no missing lines.
    batch2.stdout.fnmatch_lines(['*alphabeta_app.py*0*100%*'])
    assert 'carried over verified history for 1 file(s): alphabeta_app.py' in batch2.stdout.str()


@dist_params
def test_append_verified_supports_branch_coverage(testdir, extra_opts):
    testdir.makepyfile(branch_app=BRANCH_APP)
    testdir.makepyfile(test_branch_true=BRANCH_TRUE_TESTS)
    testdir.makepyfile(test_branch_false=BRANCH_FALSE_TESTS)

    result1 = testdir.runpytest(
        *extra_opts,
        '--cov=branch_app',
        '--cov-branch',
        '--cov-append-verified',
        '--cov-report=',
        'test_branch_true.py',
    )
    assert result1.ret == 0, result1.stdout.str() + result1.stderr.str()
    data1, _path1, _lines1, arcs1 = _file_records(testdir, 'branch_app.py')
    assert data1.has_arcs()
    # The True branch takes arc line 2 -> line 3; the False return (line 4)
    # arc (2, 4) is absent after batch 1.
    assert (2, 3) in arcs1
    assert (2, 4) not in arcs1

    result2 = testdir.runpytest(
        *extra_opts,
        '--cov=branch_app',
        '--cov-branch',
        '--cov-append-verified',
        '--cov-report=term-missing',
        'test_branch_false.py',
    )
    assert result2.ret == 0, result2.stdout.str() + result2.stderr.str()
    data2, _path2, _lines2, arcs2 = _file_records(testdir, 'branch_app.py')
    assert data2.has_arcs()
    # Both branch outcomes are present after the verified append.
    assert (2, 3) in arcs2
    assert (2, 4) in arcs2
    state = _state(testdir)
    assert state['mode'] == 'branch'
    key = next(k for k in state['files'] if k.endswith('branch_app.py'))
    assert state['files'][key]['mode'] == 'branch'


# ---------------------------------------------------------------------------
# Verification: changed source drops only that file's history; verified files
# not exercised by the current batch are retained.
# ---------------------------------------------------------------------------


def test_changed_file_history_dropped_but_verified_other_file_retained(testdir):
    _project(testdir, tests={'test_batch1': BATCH1_TESTS})
    batch1 = testdir.runpytest(
        '--cov=keepmod',
        '--cov=changemod',
        '--cov-append-verified',
        '--cov-report=',
        'test_batch1.py',
    )
    assert batch1.ret == 0, batch1.stdout.str() + batch1.stderr.str()
    _, _, keep_lines1, _ = _file_records(testdir, 'keepmod.py')
    _, _, change_lines1, _ = _file_records(testdir, 'changemod.py')
    # keep_func is called: def line 1 plus body lines 2-3.
    assert keep_lines1 == {1, 2, 3}
    # v1 change_func executed with x=1: def line 1 plus lines 2,3,4,7.
    assert change_lines1 == {1, 2, 3, 4, 7}

    # Source only changes between batches: changemod gains a header line and a
    # new assignment, shifting the executable lines. keepmod is untouched.
    _write_file(testdir, 'changemod.py', CHANGEMOD_V2)
    testdir.makepyfile(test_batch2=BATCH2_CHANGE_ONLY_TESTS)

    batch2 = testdir.runpytest(
        '--cov=keepmod',
        '--cov=changemod',
        '--cov-append-verified',
        '--cov-report=term-missing',
        'test_batch2.py',
    )
    assert batch2.ret == 0, batch2.stdout.str() + batch2.stderr.str()

    _, _, keep_lines2, _ = _file_records(testdir, 'keepmod.py')
    _, _, change_lines2, _ = _file_records(testdir, 'changemod.py')
    # keepmod was not run in batch 2 but its verified history is retained.
    assert keep_lines2 == {1, 2, 3}
    # changemod's stale v1 records were discarded; only this batch's v2 data
    # remains: def line 2, body lines 3,4,5,6 and return line 9.
    assert change_lines2 == {2, 3, 4, 5, 6, 9}
    assert 1 not in change_lines2  # v1's `def` line number is now a comment
    assert 7 not in change_lines2  # v1's `return y` line number is now `else:`

    state = _state(testdir)
    change_key = next(k for k in state['files'] if k.endswith('changemod.py'))
    keep_key = next(k for k in state['files'] if k.endswith('keepmod.py'))
    # The state proof hashes the exact source bytes on disk (makepyfile strips
    # the trailing newline of the constants).
    assert state['files'][change_key]['source_sha256'] == _disk_hash(testdir, 'changemod.py')
    assert state['files'][keep_key]['source_sha256'] == _disk_hash(testdir, 'keepmod.py')
    assert state['files'][change_key]['source_sha256'] != _hash(CHANGEMOD_V1.strip('\n'))
    tomb = state['tombstones'][change_key]
    assert any(entry['reason'] == 'source-changed' for entry in tomb)
    assert keep_key not in state['tombstones']
    batch2.stdout.fnmatch_lines(['*discarded unverified history for 1 file(s):*'])
    batch2.stdout.fnmatch_lines(['*changemod.py: source-changed*'])
    batch2.stdout.fnmatch_lines(['*carried over verified history for 1 file(s): keepmod.py*'])


def test_missing_file_old_records_discarded(testdir):
    testdir.makepyfile(gone_mod='def gone_func():\n    return 1\n')
    testdir.makepyfile(stay_mod='def stay_func():\n    return 2\n')
    testdir.makepyfile(
        test_batch1="""
import gone_mod, stay_mod


def test_both():
    gone_mod.gone_func()
    stay_mod.stay_func()
"""
    )
    testdir.makepyfile(
        test_batch2="""
import stay_mod


def test_stay():
    stay_mod.stay_func()
"""
    )
    result1 = testdir.runpytest('--cov=gone_mod', '--cov=stay_mod', '--cov-append-verified', '--cov-report=', 'test_batch1.py')
    assert result1.ret == 0, result1.stdout.str() + result1.stderr.str()

    testdir.tmpdir.join('gone_mod.py').remove()
    result2 = testdir.runpytest('--cov=gone_mod', '--cov=stay_mod', '--cov-append-verified', '--cov-report=term-missing', 'test_batch2.py')
    assert result2.ret == 0, result2.stdout.str() + result2.stderr.str()

    data = _read_data(testdir)
    names = {Path(n).name for n in data.measured_files()}
    # The missing file's history is dropped; it is not measured this batch.
    assert 'gone_mod.py' not in names
    _, _, stay_lines, _ = _file_records(testdir, 'stay_mod.py')
    assert {1, 2} <= stay_lines
    state = _state(testdir)
    gone_key = next(k for k in state['tombstones'] if k.endswith('gone_mod.py'))
    assert any(e['reason'] == 'missing-file' for e in state['tombstones'][gone_key])


def test_unproven_existing_coverage_is_discarded(testdir):
    # A plain (non-verified) run first produces .coverage with no state file.
    testdir.makepyfile(alphabeta_app=ALPHABETA_APP)
    testdir.makepyfile(test_alpha=BATCH_ALPHA_TESTS)
    testdir.makepyfile(test_beta=BATCH_BETA_TESTS)
    plain = testdir.runpytest('--cov=alphabeta_app', '--cov-report=', 'test_alpha.py')
    assert plain.ret == 0, plain.stdout.str() + plain.stderr.str()
    assert _coverage_path(testdir).exists()
    assert not _coverage_path(testdir, '.coverage-append-verified-state.json').exists()

    verified = testdir.runpytest(
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=',
        'test_beta.py',
    )
    assert verified.ret == 0, verified.stdout.str() + verified.stderr.str()
    # The pre-existing records have no proof and must not be carried over:
    # batch 2 only records the beta module import (def lines 1 and 6) and the
    # beta body (lines 7-8).
    _, _, lines, _ = _file_records(testdir, 'alphabeta_app.py')
    assert lines == {1, 6, 7, 8}, lines
    state = _state(testdir)
    key = next(k for k in state['tombstones'] if k.endswith('alphabeta_app.py'))
    assert any(e['reason'] == 'no-proof' for e in state['tombstones'][key])


# ---------------------------------------------------------------------------
# Tombstone durability: swapping .coverage back to an earlier file and
# restoring the old source must not resurrect discarded coverage.
# ---------------------------------------------------------------------------


def test_discarded_history_cannot_be_resurrected_by_restoring_old_coverage(testdir):
    testdir.makepyfile(tomb_app=TOMB_APP_V1)
    testdir.makepyfile(test_tomb1=TOMB_BATCH1_TESTS)
    testdir.makepyfile(test_tomb2=TOMB_BATCH2_TESTS)
    testdir.makepyfile(test_tomb3=TOMB_BATCH3_TESTS)

    batch1 = testdir.runpytest(
        '--cov=tomb_app',
        '--cov-append-verified',
        '--cov-report=',
        'test_tomb1.py',
    )
    assert batch1.ret == 0, batch1.stdout.str() + batch1.stderr.str()
    _, _, lines_b1, _ = _file_records(testdir, 'tomb_app.py')
    # Batch 1 reached old_only (def line 1 + body lines 2-3); importing the
    # module also executes the shared def at line 6.
    assert lines_b1 == {1, 2, 3, 6}
    # Preserve the earlier data file exactly as the release backup would.
    _copy_file(testdir, '.coverage', 'coverage.batch1.backup')
    backup_data = _read_data(testdir, 'coverage.batch1.backup')
    backup_path = next(n for n in backup_data.measured_files() if n.endswith('tomb_app.py'))
    backup_fp = _fingerprint(backup_data, backup_path)

    # Batch 2: source moves to v2 (shifted) and only shared() runs; the old
    # old_only records fail verification and are permanently discarded.
    _write_file(testdir, 'tomb_app.py', TOMB_APP_V2)
    batch2 = testdir.runpytest(
        '--cov=tomb_app',
        '--cov-append-verified',
        '--cov-report=',
        'test_tomb2.py',
    )
    assert batch2.ret == 0, batch2.stdout.str() + batch2.stderr.str()
    _, _, lines_b2, _ = _file_records(testdir, 'tomb_app.py')
    # v2 import executes both def lines (2 and 7); shared() body is 8-9.
    # Stale v1 old_only records ({1,2,3,6}) are gone.
    assert lines_b2 == {2, 7, 8, 9}, lines_b2
    state2 = _state(testdir)
    key = next(k for k in state2['tombstones'] if k.endswith('tomb_app.py'))
    assert any(e['records_sha256'] == backup_fp and e['reason'] == 'source-changed' for e in state2['tombstones'][key])

    # Now the operator restores the old source AND swaps only .coverage back
    # to the batch-1 file (the verification state sidecar stays in place).
    _write_file(testdir, 'tomb_app.py', TOMB_APP_V1)
    _copy_file(testdir, 'coverage.batch1.backup', '.coverage')

    batch3 = testdir.runpytest(
        '--cov=tomb_app',
        '--cov-append-verified',
        '--cov-report=term-missing',
        'test_tomb3.py',
    )
    assert batch3.ret == 0, batch3.stdout.str() + batch3.stderr.str()

    data3 = _read_data(testdir)
    path3 = next(n for n in data3.measured_files() if n.endswith('tomb_app.py'))
    lines_b3 = set(data3.lines(path3) or [])
    # Batch 3 itself only exercises v1 shared(): import executes def lines
    # 1 and 6, and the call covers body lines 7-8 -> {1,6,7,8}.  The restored
    # batch-1 old_only BODY lines (2,3) must not be resurrected (the def
    # line 1 is legitimately re-covered by this batch's own import).
    assert lines_b3 == {1, 6, 7, 8}, lines_b3
    state3 = _state(testdir)
    key3 = next(k for k in state3['tombstones'] if k.endswith('tomb_app.py'))
    assert any(e['records_sha256'] == backup_fp for e in state3['tombstones'][key3])
    batch3.stdout.fnmatch_lines(['*tomb_app.py: tombstoned*'])


# ---------------------------------------------------------------------------
# Reports, XML and fail-under all use the batch-written merged .coverage
# ---------------------------------------------------------------------------


def test_xml_and_fail_under_use_merged_coverage(testdir):
    testdir.makepyfile(alphabeta_app=ALPHABETA_APP)
    testdir.makepyfile(test_alpha=BATCH_ALPHA_TESTS)
    testdir.makepyfile(test_beta=BATCH_BETA_TESTS)

    batch1 = testdir.runpytest(
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=',
        'test_alpha.py',
    )
    assert batch1.ret == 0, batch1.stdout.str() + batch1.stderr.str()

    xml_path = testdir.tmpdir.join('cov.xml')
    batch2 = testdir.runpytest(
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=xml:cov.xml',
        '--cov-fail-under=100',
        'test_beta.py',
    )
    # Merged coverage is 100% (alpha + beta), so the threshold passes even
    # though batch 2 alone only covers beta.
    assert batch2.ret == 0, batch2.stdout.str() + batch2.stderr.str()
    assert xml_path.check()
    xml_text = xml_path.read_text('utf-8')
    assert 'alphabeta_app.py' in xml_text
    # Both functions' lines are marked hit in the XML (alpha body line 2
    # from batch 1, beta return line 8 from batch 2).
    assert xml_text.count('line number="2" hits="1"') >= 1
    assert xml_text.count('line number="8" hits="1"') >= 1
    batch2.stdout.fnmatch_lines(['*Required test coverage of 100% reached*'])


def test_fail_under_miss_still_persists_coverage(testdir):
    testdir.makepyfile(alphabeta_app=ALPHABETA_APP)
    testdir.makepyfile(test_alpha=BATCH_ALPHA_TESTS)
    # Batch 1 with the flag accumulates alpha only (~50% of statements).
    batch1 = testdir.runpytest(
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=',
        'test_alpha.py',
    )
    assert batch1.ret == 0
    cov_file = _coverage_path(testdir)
    assert cov_file.exists()

    batch2 = testdir.runpytest(
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=',
        '--cov-fail-under=80',
        'test_alpha.py',
    )
    # Threshold failure makes pytest exit non-zero ...
    assert batch2.ret != 0
    batch2.stdout.fnmatch_lines(['*Coverage failure: total of*less than fail-under=80*'])
    # ... but the .coverage from this batch was still successfully written.
    assert cov_file.exists()
    data = _read_data(testdir)
    assert data.measured_files()


def test_failing_tests_still_save_verified_coverage(testdir):
    testdir.makepyfile(alphabeta_app=ALPHABETA_APP)
    testdir.makepyfile(test_good=BATCH_BETA_TESTS)
    testdir.makepyfile(
        test_bad="""
import alphabeta_app as app


def test_bad():
    app.alpha()
    assert False
"""
    )
    # First batch establishes verified alpha history via a passing test.
    batch1 = testdir.runpytest(
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=',
        'test_good.py',
    )
    assert batch1.ret == 0

    # Second batch contains a failing test; coverage must still be saved and
    # the verified history carried forward.
    batch2 = testdir.runpytest(
        '--cov=alphabeta_app',
        '--cov-append-verified',
        '--cov-report=term-missing',
        'test_bad.py',
    )
    assert batch2.ret != 0
    assert _coverage_path(testdir).exists()
    _, _, lines, _ = _file_records(testdir, 'alphabeta_app.py')
    # Batch 1 (test_good -> beta) contributed beta body lines 7-8; the failing
    # batch 2 reaches alpha body lines 2-3 before its assertion.
    assert {2, 3, 7, 8} <= lines
    state = _state(testdir)
    assert state['files']


def test_flag_off_keeps_original_erase_behavior(testdir):
    # Without the new flag, a second batch does not accumulate old records.
    testdir.makepyfile(alphabeta_app=ALPHABETA_APP)
    testdir.makepyfile(test_alpha=BATCH_ALPHA_TESTS)
    testdir.makepyfile(test_beta=BATCH_BETA_TESTS)
    result1 = testdir.runpytest('--cov=alphabeta_app', '--cov-report=', 'test_alpha.py')
    assert result1.ret == 0
    result2 = testdir.runpytest('--cov=alphabeta_app', '--cov-report=', 'test_beta.py')
    assert result2.ret == 0
    _, _, lines, _ = _file_records(testdir, 'alphabeta_app.py')
    # Only beta batch lines (def line 6 plus body lines 7-8) survive the plain run.
    assert not ({2, 3} & lines)
    assert not _coverage_path(testdir, '.coverage-append-verified-state.json').exists()


# ---------------------------------------------------------------------------
# Small helpers used by assertions above
# ---------------------------------------------------------------------------


def _hash(text):
    import hashlib

    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _disk_hash(testdir, basename):
    import hashlib

    return hashlib.sha256(Path(str(testdir.tmpdir.join(basename))).read_bytes()).hexdigest()


def _fingerprint(data, path):
    from pytest_cov.append_verified import extract_records

    _mode, _records, fp = extract_records(data, path)
    return fp
