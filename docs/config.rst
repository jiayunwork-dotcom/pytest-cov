=============
Configuration
=============

This plugin provides a clean minimal set of command line options that are added to pytest.  For
further control of coverage use a coverage config file.

For example if tests are contained within the directory tree being measured the tests may be
excluded if desired by using a .coveragerc file with the omit option set::

    pytest --cov-config=.coveragerc
           --cov=myproj
           myproj/tests/

Where the .coveragerc file contains file globs::

    [run]
    omit = tests/*

For full details refer to the `coverage config file`_ documentation.

.. _`coverage config file`: https://coverage.readthedocs.io/en/latest/config.html

.. note:: Important Note

    This plugin overrides the ``parallel`` option of coverage. Unless you also run coverage without pytest-cov it's
    pointless to set those options in your ``.coveragerc``.

    If you use the ``--cov=something`` option (with a value) then coverage's ``source`` option will also get overridden.
    If you have multiple sources it might be easier to set those in ``.coveragerc`` and always use ``--cov`` (without a value)
    instead of having a long command line with ``--cov=pkg1 --cov=pkg2 --cov=pkg3 ...``.

    If you use the ``--cov-branch`` option then coverage's ``branch`` option will also get overridden.

If you wish to always add pytest-cov with pytest, you can use ``addopts`` under the ``pytest`` or ``tool:pytest`` section of
your ``setup.cfg``, or the ``tool.pytest.ini_options`` section of your ``pyproject.toml`` file.

For example, in ``setup.cfg``: ::

    [tool:pytest]
    addopts = --cov=<project-name> --cov-report html

Or for ``pyproject.toml``: ::

    [tool.pytest.ini_options]
    addopts = "--cov=<project-name> --cov-report html"

Caveats
=======

An unfortunate consequence of coverage.py's history is that ``.coveragerc`` is a magic name: it's the default file but it also
means "try to also lookup coverage configuration in ``tox.ini`` or ``setup.cfg``".

In practical terms this means that if you have multiple configuration files around (``tox.ini``, ``pyproject.toml`` or ``setup.cfg``) you
might need to use ``--cov-config`` to make coverage use the correct configuration file.

Also, if you change the working directory and also use subprocesses in a test you might also need to use ``--cov-config`` to make pytest-cov
use the expected configuration file in the subprocess.

Reference
=========

The complete list of command line options is:

--cov=PATH            Measure coverage for filesystem path. (multi-allowed)
--cov-report=type     Type of report to generate: term, term-missing,
                      annotate, html, xml, json, markdown, markdown-append, lcov (multi-allowed). term, term-
                      missing may be followed by ":skip-covered". annotate,
                      html, xml, json, markdown, markdown-append and lcov may be followed by ":DEST" where DEST
                      specifies the output location. Use --cov-report= to
                      not generate any output.
--cov-config=path     Config file for coverage. Default: .coveragerc
--no-cov-on-fail      Do not report coverage if test run fails. Default:
                      False
--no-cov              Disable coverage report completely (useful for
                      debuggers). Default: False
--cov-reset           Reset cov sources accumulated in options so far.
                      Mostly useful for scripts and configuration files.
--cov-fail-under=MIN  Fail if the total coverage is less than MIN.
--cov-append          Do not delete coverage but append to current. Default:
                      False
--cov-branch          Enable branch coverage.
--cov-context         Choose the method for setting the dynamic context.
--cov-passed-only     Only count coverage produced by tests whose setup,
                      call and teardown all passed (see below).
--cov-append-verified Accumulate coverage across several batches run in the
                      same directory, keeping only previous records that pass
                      source/type/record verification (see below). Requires
                      --cov and is mutually exclusive with --no-cov,
                      --collect-only, --cov-context, --cov-passed-only and
                      --cov-append.

Only counting passed tests
==========================

By default every executed line counts towards the coverage total, including
lines run by tests that then fail. The ``--cov-passed-only`` option changes
this so that only fully passed tests contribute::

    pytest -n 2 --cov=app --cov-branch --cov-passed-only --cov-fail-under=80

A test counts only when the reports for its ``setup``, ``call`` and
``teardown`` phases all have a plain ``passed`` outcome in the same run (and
on the same xdist worker). Tests reported as ``xfail`` or ``xpass`` never
qualify, and neither do tests whose setup or teardown fails. Coverage
measured outside those three phases (for example while collecting tests) is
ignored.

Coverage from distinct tests is merged: a line or branch counts if at least
one fully passed test reached it, even if a failing test reached it too. When
a teardown fails, the lines and branches of that particular test are dropped,
but the same lines reached by other fully passed tests still count.

With ``pytest-xdist`` every worker is judged independently. In ``--dist=each``
mode the three passing phases must come from the same worker; a pass on one
worker cannot be combined with results from another worker. If a worker dies
unexpectedly but the main process can still finish the session, tests for
which the main process already received all three passing phase results keep
their coverage, while tests whose results were never completed do not.

The main process uses this filtered coverage data to write the coverage data
file, to evaluate ``--cov-fail-under`` and to produce the requested terminal
or XML reports. When no test fully qualifies, the data file keeps no executed
lines or branches, the threshold is evaluated against 0% coverage, and XML (or
other file based) reports are neither created nor overwritten. Failing tests
still affect pytest's exit status in the usual way.

The option requires ``--cov`` and cannot be combined with ``--no-cov``,
``--cov-append``, ``--no-cov-on-fail``, ``--cov-context`` or
``--collect-only``; using any of these combinations reports a usage error and
pytest exits with status 4. When the option is not given, coverage behaves
exactly as before.

Verified append across batches
==============================

A release check is sometimes split into several pytest invocations (batches)
that all run in the same working directory and together cover the same source
tree. Plain ``--cov-append`` blindly merges the previous ``.coverage`` file:
if source files were fixed between batches, old line (or branch) numbers keep
being scored against the new code.

``--cov-append-verified`` keeps the convenience of appending across batches
but only carries over a previous file's records when all of the following are
proven against the verification state (``.coverage-append-verified-state.json``)
written by the last successful save:

* the file still exists at the path recorded in the data;
* its current source bytes hash matches the hash recorded at the last save;
* the measurement type matches (line coverage vs ``--cov-branch`` arcs);
* the recorded lines or arcs have the same fingerprint as the records saved
  last time, so the old ``.coverage`` content cannot have been swapped or
  edited unnoticed.

Any file that fails a check has only its *historical* records discarded,
using :class:`coverage.CoverageData` per file; the current batch's own
coverage is always counted with pytest-cov's normal rules. Verified files are
retained even when the current batch does not exercise them at all. Rejected
record identities are also written to a persistent tombstone list in the
state file: once a save has dropped a file's history, restoring the old source
bytes and putting an older ``.coverage`` file back cannot resurrect that
coverage.

The merged data is written to the canonical ``.coverage`` that the current
batch reports on, so the terminal report, ``--cov-fail-under`` and
``--cov-report=xml:PATH`` (and the other report formats) all use the merged
result. A batch counts as saved as soon as ``.coverage`` is written; failing
tests or a missed fail-under threshold do not prevent the save. The merge
runs once in the central process (serial runs) or the xdist master (local
``-n 2`` runs in the same directory); workers behave exactly as in ordinary
distributed runs.

A typical batch check keeps the same coverage mode for every batch (use
``--cov-branch`` in all batches or in none)::

    # batch 1 of 3 (serial)
    pytest --cov=app --cov-append-verified \
           --cov-report=term-missing --cov-report=xml:coverage-batch1.xml \
           tests/group_a

    # batch 2 of 3 (local parallel workers, same directory)
    pytest -n 2 --cov=app --cov-append-verified \
           --cov-report=term-missing --cov-report=xml:coverage-batch2.xml \
           tests/group_b

    # batch 3 of 3, enforcing the combined threshold on the merged .coverage
    pytest --cov=app --cov-append-verified \
           --cov-report=term-missing --cov-report=xml:coverage.xml \
           --cov-fail-under=80 tests/group_c

Between batches the source may be edited; records for untouched files keep
accumulating, while records for changed, moved or deleted files are dropped
and re-baselined by the batch that first measures the new source.

The option requires ``--cov`` and cannot be combined with ``--no-cov``,
``--collect-only``, ``--cov-context``, ``--cov-passed-only`` or
``--cov-append``; any such combination is a usage error and pytest exits with
status 4. When the option is omitted, coverage behaves exactly as before
(previous data is erased unless plain ``--cov-append`` is used). The
``.coverage-append-verified-state.json`` sidecar is an implementation artifact
next to ``.coverage`` (or next to the file configured via ``COVERAGE_FILE`` /
``--cov-config``); delete it together with ``.coverage`` to start a fresh
verification chain.
