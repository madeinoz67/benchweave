"""Advisory single-holder ownership for a store's database file (WP08 Task 10).

The one-coordinator rule's enforcement primitive: a live gateway holds an
exclusive ``flock`` on a marker BESIDE the store's directory
(``<data_dir>.hold`` — see :func:`hold_path` for why it is a sibling, not a
file inside the directory) for exactly as long as its app lifespan owns the
store, and the at-rest commands (backup/restore) acquire the same lock —
refusing, with the holder named, while a live coordinator owns it.

Why an OS lock and not a pid/boot-check marker: the operating system
releases the lock when the holding PROCESS DIES, so a crashed gateway can
never leave a false "held" behind — the gate cannot false-positive across
process death (the exact failure mode pid+boot-check designs have to chase).
The lockfile BODY carries holder metadata (pid, label, acquired_at) purely
so a refused command can NAME the holder in its message; the lock itself,
never the file content, is the truth. Metadata is written only after the
lock is acquired, so the body always describes the current holder; stale
content under a free lock is ignored by design.

POSIX (macOS/Linux — the supported deploy platforms; the target is systemd)
uses ``fcntl.flock``. Windows uses an ``msvcrt.locking`` region so the
gateway remains importable and the suite runnable on Windows development
checkouts; the crash-release property holds there too. Windows region locks
are mandatory rather than advisory, so the locked byte lives at a fixed
offset far beyond any metadata the body will ever hold — plain readers of
the marker file never touch it.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    import msvcrt

    _LOCK_OFFSET = 1 << 30

    def _lock_exclusive_nonblocking(fd: int) -> None:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as error:
            # Contention surfaces as EACCES; any other failure of the lock
            # call reads as held too — the safe direction (see daemon_holds).
            raise BlockingIOError(str(error)) from error

    def _lock_shared_nonblocking(fd: int) -> None:
        """The probe's observation on Windows: exclusive, as before.

        Windows region locks are mandatory and offer no shared mode, so
        two concurrent probes can still see each other as a holder here.
        That is the pre-#613 Windows behaviour, preserved deliberately
        (issue #613 row 3; the shared observation is POSIX-only).
        """
        _lock_exclusive_nonblocking(fd)

    def _unlock(fd: int) -> None:
        os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock_exclusive_nonblocking(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _lock_shared_nonblocking(fd: int) -> None:
        """The probe's observation: a SHARED lock, never an exclusive one.

        Two probes must not report each other as a holder: shared locks
        coexist with each other and conflict only with the gateway's real
        exclusive hold. An exclusive probe takes the very lock it tests,
        so a concurrent probe reads the first probe's hold as ownership
        (issue #613 row 3; the false ``supervision_hold_desync``).
        """
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class StoreHeldError(RuntimeError):
    """The store's database file is held by a live coordinator."""

    def __init__(self, holder: dict[str, Any] | None) -> None:
        self.holder = holder
        if holder:
            who = "{label} (pid {pid}, acquired {acquired_at})".format_map(
                {**{"label": "?", "pid": "?", "acquired_at": "?"}, **holder}
            )
        else:
            who = "an unidentified live holder"
        super().__init__(f"refusing: the store is held by {who}")


def sibling_path(db_path: Path, suffix: str) -> Path:
    """``<parent>/<dir><suffix>`` — a sibling of the database's RESOLVED
    data directory, the one derivation behind the whole supervision file
    family (issue #422 inc3: ``.hold``/``.pid``/``.stop``/``.log``/
    ``.supervision.jsonl``).

    Why a sibling and why RESOLVED — the same two reasons ``hold_path``
    documents, now load-bearing for the family: ``restore`` swaps the
    whole data directory with ``os.replace``, so a file inside it can be
    swapped away from a live reference while a sibling cannot; and one
    resolved directory must derive ONE family no matter which spelling
    (an alias, a relative form) named it, or two coordinators/supervisors
    using two spellings act on different sidecars for one store. A data
    dir named X beside a directory named ``X<suffix>`` refuses the open
    with EISDIR after hold acquire — the preexisting ``X.hold`` shape,
    named in STO-3's amendment.
    """
    db_path = Path(db_path)
    data_dir = db_path.parent.resolve()
    return data_dir.parent / (data_dir.name + suffix)


def hold_path(db_path: Path) -> Path:
    """The advisory lock file that marks ownership of ``db_path``.

    The marker is a SIBLING of the database's directory —
    ``<parent>/<dir>.hold`` for ``<parent>/<dir>/<db>`` — never a file
    inside that directory: ``restore`` swaps the whole data directory with
    ``os.replace`` while the hold is taken, and on Windows a directory
    containing ANY open descriptor (the held marker's own fd included)
    cannot be renamed (WinError 5; a ``FILE_SHARE_DELETE`` handle does not
    help — verified against ``MoveFileExW``). Living outside the swapped
    directory, the held lock also stays anchored to the same inode across
    the swap, so the swap window never exists un-anchored.

    The data dir is RESOLVED before the marker is derived, so every
    spelling of one directory (a symlink alias and its real path, a
    relative and an absolute form) derives the SAME marker — without this,
    two coordinators using two spellings hold simultaneously and
    ``os.replace`` can swap the store out from under a live holder. The
    hold is therefore per data dir, not per database file: two stores in
    one resolved directory share one marker (``demo``'s per-store probing
    walks each db file's marker and sees the shared file twice — the
    contention is real, not spurious). A bare relative db filename maps to
    the current directory's marker, safe-direction contention. One-release
    note: a deployment whose data dir is ITSELF a symlink previously
    derived its marker from the alias spelling; after this change the
    marker lives beside the RESOLVED directory, and the old spelling's
    marker is a stale leftover to delete.
    """
    return sibling_path(db_path, ".hold")


def _read_holder(path: Path) -> dict[str, Any] | None:
    """Best-effort metadata read (never trusted for the held/free decision)."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        parsed: object = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def holder_info(db_path: Path) -> dict[str, Any] | None:
    """Holder metadata for ``db_path``'s lock file, if any (advisory only)."""
    return _read_holder(hold_path(db_path))


class StoreHold:
    """An exclusive advisory hold over one store's database file.

    Context-manager or explicit ``acquire``/``release``; the hold lives
    exactly as long as the owning coordinator (a serving gateway's lifespan,
    or one at-rest command's execution window).
    """

    def __init__(self, db_path: Path, *, label: str) -> None:
        self._db_path = Path(db_path)
        self._label = label
        self._fd: int | None = None

    def acquire(self) -> None:
        """Take the exclusive hold; raise :class:`StoreHeldError` (naming the
        current holder) if a live coordinator already owns the store."""
        path = hold_path(self._db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            _lock_exclusive_nonblocking(fd)
            # Written only under the held lock: the body names the CURRENT
            # holder, never a refused contender.
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(
                fd,
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "label": self._label,
                        "acquired_at": datetime.now(UTC).isoformat(),
                    }
                ).encode("utf-8"),
            )
            os.fsync(fd)
        except BlockingIOError as error:
            os.close(fd)
            raise StoreHeldError(_read_holder(path)) from error
        except OSError:
            # Any other failure must not leak the descriptor (review M3).
            os.close(fd)
            raise
        self._fd = fd

    def release(self) -> None:
        """Drop the hold (a no-op when not held)."""
        if self._fd is None:
            return
        _unlock(self._fd)
        os.close(self._fd)
        self._fd = None

    def __enter__(self) -> StoreHold:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def daemon_holds(db_path: Path) -> bool:
    """True iff a live coordinator currently holds the store's advisory lock.

    The probe never writes and never trusts the file body — only the lock
    state decides, so a crashed holder's leftover marker cannot read as
    "held". It takes the lock SHARED on POSIX: compatible with every other
    probe, incompatible with the gateway's exclusive hold, so concurrent
    probes can never read each other as a holder (issue #613 row 3).
    """
    db_path = Path(db_path)
    path = hold_path(db_path)
    if not path.exists():
        return False
    try:
        # Read-only suffices for the lock probe (review M3): it never writes,
        # and a read-only open works where a write open could not (e.g. a
        # 0600 marker owned by the gateway's user, probed by the operator).
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        return False
    except PermissionError:
        # T10 review carry, direction PINNED (Task 11): an unreadable hold
        # marker reads as HELD. For the anti-coordinate rule (ISC-12) the
        # safe direction is held-true — a false "free" risks exactly the
        # second coordinator the gate exists to prevent, while a false
        # "held" in this single-operator loopback context is a cheap,
        # truthful retry once the operator fixes the permissions.
        return True
    try:
        _lock_shared_nonblocking(fd)
    except BlockingIOError:
        os.close(fd)
        return True
    _unlock(fd)
    os.close(fd)
    return False
