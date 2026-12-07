.. _isolate-run:

Isolating runs that share COVERAGE_FILE
=======================================

Normally every pytest invocation that enables ``--cov`` erases the coverage
data file at startup and rewrites it when the run finishes. If you run two
test suites in parallel in the same directory and point them at the same
``COVERAGE_FILE``, they corrupt each other's results:

* the invocation that starts later erases the data the earlier one is still
  collecting (or already delivered),
* the invocation that finishes first leaves its data behind to be picked up
  by the other one.

The ``--cov-isolate-run`` option makes such concurrent invocations safe.

Usage
-----

.. code-block:: bash

    export COVERAGE_FILE=/absolute/path/to/.coverage
    pytest --cov=app --cov-isolate-run                        # invocation 1, in parallel with:
    pytest --cov=app --cov-isolate-run -n 4 --dist=load       # invocation 2

The option works for single-process runs and for local pytest-xdist runs
with ``--dist=load`` or ``--dist=each``. Line data, branch data
(``--cov-branch``) and per-test contexts (``--cov-context=test``) all stay
within the boundary of the invocation (and its own workers) that produced
them.

Requirements
------------

``--cov-isolate-run`` is validated before any coverage engine is started.
pytest exits with the usage error status (4) and leaves the data file
untouched if:

* ``--cov`` is not enabled,
* ``COVERAGE_FILE`` is not set,
* ``COVERAGE_FILE`` is not an absolute path,
* the parent directory of ``COVERAGE_FILE`` does not exist,
* ``COVERAGE_FILE`` exists but is not a regular file (it may also simply not
  exist yet), or
* it is combined with ``--cov-append``, ``--cov-passed-only``, ``--no-cov``
  or ``--no-cov-on-fail``.

Without ``--cov-isolate-run`` nothing changes: the shared data file is
erased and rewritten in place as before.

How it works
------------

When the option is enabled, the invocation redirects ``COVERAGE_FILE`` to a
private data file named ``<COVERAGE_FILE>.isolate-<pid>-<token>`` before the
coverage engine starts. Everything the invocation does - erasing, collecting
(including from its xdist workers), combining and saving - happens inside
that private namespace, so a later start can never delete data that belongs
to another invocation, and one invocation's records never leak into another
invocation's results.

The terminal and JSON reports and ``--cov-fail-under`` are produced from the
invocation's own combined data, even if another invocation has already
delivered its results to the shared path. Test failures and coverage gate
failures keep pytest's usual exit statuses, and the run's coverage data is
still delivered.

Delivery
--------

The shared ``COVERAGE_FILE`` keeps its previous complete data (or keeps not
existing) for the whole run. Only when the run has finished and its reports
were produced does the invocation publish: the private data file is
atomically renamed over the shared path, so any reader that opens
``COVERAGE_FILE`` with Coverage.py immediately sees one complete data set -
never a partially written file. When two invocations deliver one after
another, the later delivery replaces the earlier one.

If the pytest main process is force-killed while tests are still running,
the shared file is left exactly as it was: publishing only happens at the
very end of a run. Leftover private shards of the killed run
(``<COVERAGE_FILE>.isolate-*``) are never combined into later invocations
and are never deleted by them either - a leftover might still belong to an
invocation that is currently running. Once no isolated run is active you can
remove any stale ``<COVERAGE_FILE>.isolate-*`` files by hand.
