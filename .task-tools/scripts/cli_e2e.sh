#!/usr/bin/env bash
# End-to-end CLI verification for --cov-append-verified (not part of the repo).
set -u
PY=/workspace/.task-tools/venv/bin/python
PYTEST=/workspace/.task-tools/venv/bin/pytest
ROOT=/workspace/.task-tools/scratch/cli-e2e
rm -rf "$ROOT"
mkdir -p "$ROOT"
cd "$ROOT" || exit 99

fail=0
check() { # description, condition command...
  local desc="$1"; shift
  if "$@" >/dev/null 2>&1; then
    echo "PASS: $desc"
  else
    echo "FAIL: $desc"; fail=1
  fi
}

cat > app.py <<'EOF'
def alpha():
    a = 1
    return a


def beta():
    b = 2
    return b
EOF

cat > test_batch1.py <<'EOF'
import app


def test_alpha():
    assert app.alpha() == 1
EOF

cat > test_batch2.py <<'EOF'
import app


def test_beta():
    assert app.beta() == 2
EOF

# Batch 1: serial
$PYTEST --cov=app --cov-append-verified --cov-report=term-missing --cov-report=xml:batch1.xml test_batch1.py > batch1.out 2>&1
check "batch1 exits 0" test $? -eq 0
$PY - <<'PYEOF'
import coverage
d = coverage.CoverageData('.coverage'); d.read()
f = next(n for n in d.measured_files() if n.endswith('app.py'))
lines = set(d.lines(f))
assert lines == {1, 2, 3, 6}, lines  # defs 1,6 from import; alpha body 2,3
print('batch1 lines:', sorted(lines))
PYEOF
check "batch1 alpha lines only (plus import defs)" test $? -eq 0
cp .coverage coverage.batch1.bak

# Batch 2: local -n 2, same directory, same source, beta tests + xml + threshold
$PYTEST -n 2 --cov=app --cov-append-verified \
  --cov-report=term-missing --cov-report=xml:batch2.xml \
  --cov-fail-under=100 test_batch2.py > batch2.out 2>&1
rc=$?
echo "--- batch2 tail ---"; tail -12 batch2.out
check "batch2 -n2 exits 0 with merged 100% threshold" test $rc -eq 0
$PY - <<'PYEOF'
import coverage, json
d = coverage.CoverageData('.coverage'); d.read()
f = next(n for n in d.measured_files() if n.endswith('app.py'))
lines = set(d.lines(f))
assert lines == {1, 2, 3, 6, 7, 8}, lines
s = json.load(open('.coverage-append-verified-state.json'))
assert s['tombstones'] == {}
print('batch2 merged lines:', sorted(lines))
PYEOF
check "batch2 union lines" test $? -eq 0
grep -q "100%" batch2.out && check "terminal report shows 100%" true
grep -q 'line number="8" hits="1"' batch2.xml && check "batch2 XML contains beta line hit" true
grep -q 'line number="2" hits="1"' batch2.xml && check "batch2 XML retains alpha line from batch1" true

# --- Stale source + swap-back tombstone scenario ---------------------------
cat > app.py <<'EOF'
# v2 header shifts lines
def alpha():
    a = 1
    return a


def beta():
    b = 2
    return b
EOF
cat > test_batch3.py <<'EOF'
import app


def test_beta_v2():
    assert app.beta() == 2
EOF
$PYTEST --cov=app --cov-append-verified --cov-report=term-missing test_batch3.py > batch3.out 2>&1
check "batch3 (changed source) exits 0" test $? -eq 0
grep -q "app.py: source-changed" batch3.out && check "batch3 notes source-changed discard" true
$PY - <<'PYEOF'
import coverage
d = coverage.CoverageData('.coverage'); d.read()
f = next(n for n in d.measured_files() if n.endswith('app.py'))
lines = set(d.lines(f))
# v2 layout: header 1; alpha def 2/body3,4; blanks5,6; beta def7/body8,9
assert lines == {2, 7, 8, 9}, lines
print('batch3 (v2) lines:', sorted(lines))
PYEOF
check "batch3 stale alpha history dropped" test $? -eq 0

# Restore old source and swap ONLY .coverage back to batch1 file
cp coverage.batch1.bak .coverage
cat > app.py <<'EOF'
def alpha():
    a = 1
    return a


def beta():
    b = 2
    return b
EOF
cat > test_batch4.py <<'EOF'
import app


def test_beta_restored():
    assert app.beta() == 2
EOF
$PYTEST --cov=app --cov-append-verified --cov-report=term-missing test_batch4.py > batch4.out 2>&1
check "batch4 (swap-back) exits 0" test $? -eq 0
tail -8 batch4.out
grep -q "app.py: tombstoned" batch4.out && check "batch4 reports tombstoned rejection" true
$PY - <<'PYEOF'
import coverage
d = coverage.CoverageData('.coverage'); d.read()
f = next(n for n in d.measured_files() if n.endswith('app.py'))
lines = set(d.lines(f))
# Batch4 own data: v1 import defs {1,6} + beta body {7,8}; old alpha body {2,3} blocked
assert lines == {1, 6, 7, 8}, lines
print('batch4 lines after swap-back:', sorted(lines))
PYEOF
check "swap-back cannot resurrect dropped alpha body lines" test $? -eq 0

# --- Usage errors -----------------------------------------------------------
$PYTEST --cov-append-verified >/dev/null 2>&1; check "no --cov => exit 4" test $? -eq 4
$PYTEST --cov=app --cov-append-verified --no-cov >/dev/null 2>&1; check "--no-cov => exit 4" test $? -eq 4
$PYTEST --cov=app --cov-append-verified --collect-only >/dev/null 2>&1; check "--collect-only => exit 4" test $? -eq 4
$PYTEST --cov=app --cov-append-verified --cov-context=test >/dev/null 2>&1; check "--cov-context => exit 4" test $? -eq 4
$PYTEST --cov=app --cov-append-verified --cov-passed-only >/dev/null 2>&1; check "--cov-passed-only => exit 4" test $? -eq 4
$PYTEST --cov=app --cov-append-verified --cov-append >/dev/null 2>&1; check "--cov-append => exit 4" test $? -eq 4

echo
if [ "$fail" -eq 0 ]; then echo "ALL CLI E2E CHECKS PASSED"; else echo "SOME CLI E2E CHECKS FAILED"; fi
exit $fail
