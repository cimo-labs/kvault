"""Atomic file writes and a per-KB write lock.

The lock serializes mutating operations from concurrent kvault threads and processes
(agents, cron pipelines, interactive sessions) against one knowledge base.
It is deliberately simple: a lock directory created with an atomic ``mkdir``,
an owner file for diagnostics, staleness detection at acquire time, and an
atomic rename-then-remove break so two waiters can never free the same lock
twice.  Hostnames are not recorded as identity — this targets single-machine
deployments where hostnames drift with DHCP.
"""

import errno
import json
import os
import shutil
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Tuple, Union

LOCK_DIR_NAME = "lock"
OWNER_FILE_NAME = "owner.json"

# A lock whose owner process is gone is breakable after this grace period
# (covers the window between mkdir and the owner file landing).
_DEAD_OWNER_GRACE_SECONDS = 5.0
# A lock with malformed owner metadata expires after this long.
_HARD_STALE_SECONDS = 600.0


class LockError(RuntimeError):
    """Raised when the KB write lock cannot be acquired."""


def atomic_write_text(path: Union[str, Path], content: str) -> None:
    """Write *content* to *path* atomically via a same-directory temp file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        # Windows interprets os.kill(pid, 0) as a console control event.
        # A synchronization-only handle can report exit without signaling.
        try:
            import _winapi
        except ImportError:
            return True
        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OverflowError:
            return False  # outside the range of a process identifier
        except OSError as exc:
            # A nonexistent PID gives ERROR_INVALID_PARAMETER. Access denied
            # and other inconclusive results must leave a possible owner alone.
            return getattr(exc, "winerror", None) != 87
        try:
            return _winapi.WaitForSingleObject(handle, 0) != _winapi.WAIT_OBJECT_0
        except OSError:
            return True
        finally:
            _winapi.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, OverflowError):
        return False
    except OSError:
        # Inconclusive (including permission denied): keep the possible owner.
        return True
    return True


@contextmanager
def _acquisition_gate(parent: Path, *, wait: bool = False) -> Iterator[bool]:
    """Serialize changes of lock-directory ownership, including crash recovery.

    The kernel releases this brief guard when its descriptor closes or the
    process dies. The canonical lock directory still guards the actual write.
    """
    if sys.platform == "win32":
        import msvcrt

        fd = os.open(parent / "lock.guard", os.O_RDWR | os.O_CREAT, 0o666)
    else:
        import fcntl

        fd = os.open(parent, os.O_RDONLY)
    try:
        try:
            if sys.platform == "win32":
                # Byte ranges may extend past EOF. Every handle starts at 0.
                msvcrt.locking(fd, msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if wait or exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK):
                raise
            yield False
        else:
            try:
                yield True
            finally:
                # A fork can inherit a duplicate of the open file description.
                # Explicit unlock releases the gate while that duplicate is open.
                if sys.platform == "win32":
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


class _ThreadLocks(threading.local):
    def __init__(self) -> None:
        # A fork inherits the calling thread's memory but not ownership of the
        # parent's lock directory. PID is therefore part of the local key.
        self.depths: Dict[Tuple[int, Path], int] = {}
        self.holds: Dict[Tuple[int, object], int] = {}


class KBWriteLock:
    """Per-KB advisory write lock, reentrant in the owning thread.

    Usage::

        with KBWriteLock(kg_root):
            ...mutate the KB...
    """

    _local = _ThreadLocks()

    def __init__(self, kg_root: Union[str, Path], timeout: float = 10.0):
        self.root = Path(kg_root).expanduser().resolve()
        self.timeout = timeout
        self.lock_dir = self.root / ".kvault" / LOCK_DIR_NAME
        #: Contention diagnostics for the caller to report. Both were entirely
        #: silent before: a caller could block for ten seconds, or destroy
        #: another process's lock, with no record anywhere.
        self.waited_ms: float = 0.0
        self.broke_stale: bool = False

    # -- staleness ---------------------------------------------------------

    def _owner_metadata(self) -> Optional[Dict[str, Any]]:
        owner_file = self.lock_dir / OWNER_FILE_NAME
        try:
            owner = json.loads(owner_file.read_text(encoding="utf-8"))
            return owner if isinstance(owner, dict) else {}
        except FileNotFoundError:
            return None
        except ValueError:
            return {}

    def _lock_age_seconds(self) -> Optional[float]:
        try:
            return max(0.0, time.time() - self.lock_dir.stat().st_mtime)
        except OSError:
            return None

    def _is_stale(self) -> bool:
        age = self._lock_age_seconds()
        if age is None:
            return False
        if age < _DEAD_OWNER_GRACE_SECONDS:
            return False
        try:
            owner = self._owner_metadata()
        except OSError:
            return False  # an unreadable owner may still be alive
        if owner is None:
            # Past the grace period with no owner file: crashed
            # between mkdir and the owner write.
            return True
        pid = owner.get("pid")
        if type(pid) is not int:
            return age > _HARD_STALE_SECONDS
        return not _pid_alive(pid)

    def _break_stale(self) -> bool:
        """Break a stale lock atomically; returns True only if WE broke it.

        Losing the rename race is fine — but it must not be *reported* as a
        break, or both waiters claim the single break and a --strict pipeline
        fails a process that performed a perfectly normal acquire.
        """
        tombstone = self.lock_dir.parent / f"{LOCK_DIR_NAME}.stale.{uuid.uuid4().hex}"
        try:
            os.rename(self.lock_dir, tombstone)
        except OSError:
            return False  # someone else broke or refreshed it first
        shutil.rmtree(tombstone, ignore_errors=True)
        return True

    # -- acquire/release ---------------------------------------------------

    def _try_acquire(self) -> Tuple[bool, bool]:
        """Return (acquired, stale_lock_broken) without waiting."""
        if self.lock_dir.exists() and not self._is_stale():
            return False, False
        parent = self.lock_dir.parent
        parent.mkdir(parents=True, exist_ok=True)
        with _acquisition_gate(parent) as ready:
            if not ready:
                return False, False
            try:
                self.lock_dir.mkdir()
            except FileExistsError:
                # Another waiter may already have replaced the stale holder.
                # Recheck with exclusive access to ownership transitions.
                return False, self._is_stale() and self._break_stale()
            try:
                atomic_write_text(
                    self.lock_dir / OWNER_FILE_NAME,
                    json.dumps(
                        {"pid": os.getpid(), "acquired_at": datetime.now(timezone.utc).isoformat()}
                    ),
                )
            except BaseException:
                shutil.rmtree(self.lock_dir, ignore_errors=True)
                raise
            return True, False

    def acquire(self) -> None:
        key = (os.getpid(), self.root)
        instance = (key[0], self)
        depths = self._local.depths
        holds = self._local.holds
        if key in depths:
            if instance not in holds:
                self.waited_ms = 0.0
                self.broke_stale = False
            depths[key] += 1
            holds[instance] = holds.get(instance, 0) + 1
            return

        started = time.monotonic()
        deadline = started + self.timeout
        broke_stale = False
        while True:
            acquired, broke = self._try_acquire()
            if not acquired:
                if broke:
                    broke_stale = True
                    continue
                if time.monotonic() >= deadline:
                    try:
                        owner = self._owner_metadata() or {}
                    except OSError:
                        owner = {}
                    raise LockError(
                        f"Could not acquire KB write lock at {self.lock_dir} "
                        f"within {self.timeout:.0f}s (held by pid {owner.get('pid', '?')}). "
                        "If no kvault process is running, the lock will expire on its own."
                    )
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
                continue

            self.waited_ms = (time.monotonic() - started) * 1000.0
            self.broke_stale = broke_stale
            depths[key] = 1
            holds[instance] = 1
            return

    def release(self) -> None:
        key = (os.getpid(), self.root)
        instance = (key[0], self)
        depths = self._local.depths
        holds = self._local.holds
        if instance not in holds:
            raise LockError(f"This thread has not acquired the KB write lock at {self.lock_dir}")
        if depths[key] > 1:
            depths[key] -= 1
        else:
            # A releaser may pause after removing owner.json. Prevent a
            # reclaimer from replacing the directory until cleanup completes.
            with _acquisition_gate(self.lock_dir.parent, wait=True):
                shutil.rmtree(self.lock_dir)
            del depths[key]
        if holds[instance] == 1:
            del holds[instance]
        else:
            holds[instance] -= 1

    def __enter__(self) -> "KBWriteLock":
        self.acquire()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.release()


__all__ = ["KBWriteLock", "LockError", "atomic_write_text"]
