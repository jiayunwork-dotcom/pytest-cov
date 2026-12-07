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
