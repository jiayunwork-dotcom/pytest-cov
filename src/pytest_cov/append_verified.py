"""Verified append of coverage data across several pytest batches.

The ``--cov-append-verified`` option accumulates coverage records from multiple
pytest invocations that share the same working directory (for example a
release check split into several test batches).

Unlike plain ``--cov-append`` this never trusts the previous ``.coverage``
file blindly.  A record set carried over from a previous successful save is
accepted only when all of the following hold for its file:

* the file still exists at the path recorded in the data;
* the current source bytes are identical to the bytes recorded by the
  verification state written at the last successful save;
* the measurement type (line vs branch) matches that saved state;
* the recorded lines or arcs have the exact fingerprint stored in that
  state, proving that the records are the ones produced by the last save.

Files that fail any check have only their *historical* records dropped (the
current batch's own data is untouched).  A persistent tombstone list remembers
the exact record identities that were discarded, so restoring an older
``.coverage`` file (and even restoring the older source bytes) cannot bring
that coverage back.

The carried-over records are assembled with
:class:`coverage.data.CoverageData` (one entry per verified file) and merged
into the data that pytest-cov produced for the current batch.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import suppress
from datetime import datetime
from datetime import timezone
from pathlib import Path
from typing import Any

from coverage.data import CoverageData

#: Format marker for the sidecar verification state file.
STATE_FORMAT = 'pytest-cov-append-verified/1'
#: Suffix appended to the coverage data file name for the state file.
#: The leading dash (instead of a dot) keeps the file out of coverage.py's
#: ``.coverage.*`` parallel-file combine glob.
STATE_NAME_SUFFIX = '-append-verified-state.json'

#: Verification rejection reasons (also recorded in tombstones/info).
REASON_TOMBSTONED = 'tombstoned'
REASON_NO_PROOF = 'no-proof'
REASON_MISSING_FILE = 'missing-file'
REASON_SOURCE_CHANGED = 'source-changed'
REASON_TYPE_MISMATCH = 'type-mismatch'
REASON_RECORDS_MISMATCH = 'records-mismatch'
REASON_MODE_INCOMPATIBLE = 'mode-incompatible'


def state_path_for(data_file: str | os.PathLike[str]) -> Path:
    """Return the sidecar state path for a coverage data file path."""
    path = Path(data_file).resolve()
    return path.with_name(path.name + STATE_NAME_SUFFIX)


def normalize_path(path: str | os.PathLike[str]) -> str:
    """Normalize a recorded file path for use as a state key."""
    return os.path.normcase(Path(path).resolve())


def sha256_file(path: str | os.PathLike[str]) -> str | None:
    """Hash a file's bytes, returning ``None`` when it cannot be read."""
    try:
        digest = hashlib.sha256()
        with Path(path).open('rb') as handle:
            for chunk in iter(lambda: handle.read(65536), b''):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def records_fingerprint(mode: str, records: list[Any]) -> str:
    """Canonical fingerprint of a sorted line list or arc pair list."""
    payload = json.dumps(records, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def extract_records(data: CoverageData, path: str) -> tuple[str, list[Any], str]:
    """Return ``(mode, sorted_records, fingerprint)`` for one measured file."""
    if data.has_arcs():
        arcs = sorted((int(src), int(dst)) for src, dst in (data.arcs(path) or []))
        return 'branch', arcs, records_fingerprint('branch', arcs)
    lines = sorted(int(line) for line in (data.lines(path) or []))
    return 'line', lines, records_fingerprint('line', lines)


def fresh_state() -> dict[str, Any]:
    return {
        'format': STATE_FORMAT,
        'updated_at': None,
        'mode': None,
        'files': {},
        'tombstones': {},
    }


def load_state(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Load the verification state, tolerating missing or corrupt files."""
    try:
        with Path(path).open(encoding='utf-8') as handle:
            payload = json.load(handle)
    except (OSError, ValueError):
        return fresh_state()
    if not isinstance(payload, dict) or payload.get('format') != STATE_FORMAT:
        return fresh_state()
    payload.setdefault('files', {})
    payload.setdefault('tombstones', {})
    if not isinstance(payload['files'], dict) or not isinstance(payload['tombstones'], dict):
        return fresh_state()
    return payload


def atomic_write_json(path: str | os.PathLike[str], payload: dict[str, Any]) -> None:
    """Write JSON atomically (temp file in the same directory plus replace)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=target.name + '.', suffix='.tmp', dir=target.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.replace(target)
    except BaseException:
        with suppress(OSError):
            tmp_path.unlink()
        raise


def format_verified_note(info: dict[str, Any]) -> str:
    """Render a short terminal note describing the merge decisions."""
    lines: list[str] = []
    kept = info.get('kept', [])
    dropped = info.get('dropped', [])
    if kept:
        names = ', '.join(Path(item['path']).name for item in kept)
        lines.append(f'coverage append-verified: carried over verified history for {len(kept)} file(s): {names}')
    if dropped:
        lines.append(f'coverage append-verified: discarded unverified history for {len(dropped)} file(s):')
        for item in dropped:
            lines.append(f'  - {Path(item["path"]).name}: {item["reason"]}')
    if info.get('state_error'):
        lines.append(f'coverage append-verified: WARNING could not write verification state: {info["state_error"]}')
    return '\n'.join(lines) + ('\n' if lines else '')


class VerifiedAppend:
    """Carry verified previous-batch records into the current batch data."""

    def __init__(self, state_path: str | os.PathLike[str]):
        self.state_path = Path(state_path)
        self.state = load_state(self.state_path)
        # In-memory snapshot of the previous canonical .coverage, taken before
        # pytest-cov erases/recreates the data file for the current batch.
        self.old_data = CoverageData(no_disk=True)
        self.has_old_data = False
        self.snapshot_error: str | None = None

    @classmethod
    def snapshot(cls, data_file: str | os.PathLike[str], state_path: str | os.PathLike[str]) -> VerifiedAppend:
        """Snapshot the previous coverage data file and load the state."""
        instance = cls(state_path)
        data_path = Path(data_file)
        if data_path.is_file():
            try:
                source = CoverageData(basename=os.fspath(data_path))
                source.read()
                instance.old_data.update(source)
                instance.has_old_data = True
            except Exception as exc:  # any unreadable old file means "no proof"
                instance.snapshot_error = repr(exc)
                instance.old_data = CoverageData(no_disk=True)
                instance.has_old_data = False
        return instance

    def _is_tombstoned(self, key: str, mode: str, records_fp: str) -> bool:
        for entry in self.state['tombstones'].get(key, ()):
            if entry.get('mode') == mode and entry.get('records_sha256') == records_fp:
                return True
        return False

    def _add_tombstone(
        self,
        key: str,
        *,
        mode: str,
        records_fp: str,
        reason: str,
        source_sha256: str | None = None,
    ) -> None:
        entries = self.state['tombstones'].setdefault(key, [])
        for entry in entries:
            if entry.get('mode') == mode and entry.get('records_sha256') == records_fp:
                return
        entries.append(
            {
                'mode': mode,
                'records_sha256': records_fp,
                'source_sha256': source_sha256,
                'reason': reason,
                'at': datetime.now(timezone.utc).isoformat(),
            }
        )

    def verify_file(self, path: str) -> tuple[bool, str | None]:
        """Verify one old record file against the saved proof state.

        Returns ``(kept, reason)``.  Rejected identities are recorded in the
        persistent tombstone list.
        """
        key = normalize_path(path)
        mode, _records, records_fp = extract_records(self.old_data, path)
        current_source_hash = sha256_file(path)

        if self._is_tombstoned(key, mode, records_fp):
            return False, REASON_TOMBSTONED

        entry = self.state['files'].get(key)
        if entry is None:
            # No proof from the last successful save: the record set cannot
            # be trusted, even if the .coverage file itself looks valid.
            self._add_tombstone(key, mode=mode, records_fp=records_fp, reason=REASON_NO_PROOF)
            return False, REASON_NO_PROOF

        if not Path(path).is_file():
            self._add_tombstone(
                key,
                mode=mode,
                records_fp=records_fp,
                reason=REASON_MISSING_FILE,
                source_sha256=entry.get('source_sha256'),
            )
            return False, REASON_MISSING_FILE

        if entry.get('mode') != mode:
            self._add_tombstone(
                key,
                mode=mode,
                records_fp=records_fp,
                reason=REASON_TYPE_MISMATCH,
                source_sha256=entry.get('source_sha256'),
            )
            return False, REASON_TYPE_MISMATCH

        if entry.get('records_sha256') != records_fp:
            self._add_tombstone(
                key,
                mode=mode,
                records_fp=records_fp,
                reason=REASON_RECORDS_MISMATCH,
                source_sha256=entry.get('source_sha256'),
            )
            return False, REASON_RECORDS_MISMATCH

        if entry.get('source_sha256') != current_source_hash:
            # Preserve the identity that the last save actually proved (from
            # the state entry).  If the source is later restored and an older
            # .coverage is put back, the tombstone still blocks the revival.
            self._add_tombstone(
                key,
                mode=mode,
                records_fp=records_fp,
                reason=REASON_SOURCE_CHANGED,
                source_sha256=entry.get('source_sha256'),
            )
            return False, REASON_SOURCE_CHANGED

        return True, None

    def _copy_verified_records(self, kept_data: CoverageData, path: str, branch_mode: bool) -> None:
        """Copy one verified file's records into the merge data."""
        if branch_mode:
            arcs = self.old_data.arcs(path) or []
            kept_data.add_arcs({path: dict.fromkeys(arcs)})
        else:
            lines = self.old_data.lines(path) or []
            kept_data.add_lines({path: dict.fromkeys(lines)})

    def merge_into(self, cov: Any) -> dict[str, Any]:
        """Merge verified previous records into ``cov``'s current data and save.

        ``cov`` is the pytest-cov controller's reporting ``Coverage`` object
        whose data file is the canonical ``.coverage`` produced by this batch.
        The merged data is saved through ``cov.save()`` so the same object
        (and therefore the terminal/XML/fail-under reporting) sees the union.
        """
        target = cov.get_data()
        target_branch = bool(target.has_arcs())
        info: dict[str, Any] = {
            'kept': [],
            'dropped': [],
            'state_path': os.fspath(self.state_path),
            'state_error': None,
            'snapshot_error': self.snapshot_error,
        }

        kept_data = CoverageData(no_disk=True)
        # Initialize the measurement mode so empty/touched files are valid.
        if target_branch:
            kept_data.add_arcs({})
        else:
            kept_data.add_lines({})

        if self.has_old_data and self.old_data.measured_files():
            old_branch = bool(self.old_data.has_arcs())
            old_files = sorted(self.old_data.measured_files())
            if old_branch != target_branch:
                # Line and arc records cannot be combined in one database; the
                # previous history predates a coverage-type switch and must not
                # be mixed into this batch's data.
                for path in old_files:
                    mode, _records, records_fp = extract_records(self.old_data, path)
                    self._add_tombstone(
                        normalize_path(path),
                        mode=mode,
                        records_fp=records_fp,
                        reason=REASON_MODE_INCOMPATIBLE,
                    )
                    info['dropped'].append({'path': path, 'reason': REASON_MODE_INCOMPATIBLE})
            else:
                for path in old_files:
                    kept, reason = self.verify_file(path)
                    if kept:
                        self._copy_verified_records(kept_data, path, target_branch)
                        info['kept'].append({'path': path})
                    else:
                        info['dropped'].append({'path': path, 'reason': reason})

            if kept_data.measured_files():
                target.update(kept_data)

        # The coverage data save is the batch's persistence point: tests may
        # have failed or the fail-under threshold may be missed, but reaching
        # this save means the batch's .coverage (with verified history) is on
        # disk.
        cov.save()

        # Rebuild the proof state from the final saved data so the next batch
        # can prove exactly what this save wrote.
        self.state['mode'] = 'branch' if target.has_arcs() else 'line'
        files_state: dict[str, Any] = {}
        for path in sorted(target.measured_files()):
            mode, _records, records_fp = extract_records(target, path)
            files_state[normalize_path(path)] = {
                'path': path,
                'mode': mode,
                'source_sha256': sha256_file(path),
                'records_sha256': records_fp,
            }
        self.state['files'] = files_state
        self.state['updated_at'] = datetime.now(timezone.utc).isoformat()
        try:
            atomic_write_json(self.state_path, self.state)
        except OSError as exc:
            info['state_error'] = repr(exc)

        return info
