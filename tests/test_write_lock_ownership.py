"""Check that a revision guard serializes cooperating writers across threads and processes."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import errno
import os
import sys
import time
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kvault.core import locks
from kvault.core.locks import KBWriteLock, LockError


def test_reentrant_lock_excludes_other_threads(empty_kb):
    def try_other_thread():
        with KBWriteLock(empty_kb, timeout=0):
            return True

    holder = KBWriteLock(empty_kb)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with holder, KBWriteLock(empty_kb):
            with pytest.raises(LockError):
                pool.submit(try_other_thread).result()
            with pytest.raises(LockError):
                pool.submit(holder.release).result()
        assert pool.submit(try_other_thread).result()


def _age_directory(lock_dir):
    old = time.time() - 3600
    os.utime(lock_dir, (old, old))


def test_a_long_running_writer_keeps_its_lock(empty_kb):
    with ThreadPoolExecutor(max_workers=1) as pool, KBWriteLock(empty_kb) as owner:
        _age_directory(owner.lock_dir)
        with pytest.raises(LockError):
            pool.submit(KBWriteLock(empty_kb, timeout=0).acquire).result(timeout=10)
        assert owner._owner_metadata()["pid"] == os.getpid()


def test_unreadable_owner_file_is_not_reclaimed(empty_kb, monkeypatch):
    waiter = KBWriteLock(empty_kb, timeout=0)
    waiter.lock_dir.mkdir(parents=True)
    owner = waiter.lock_dir / "owner.json"
    owner.write_text('{"pid": 1234}')
    _age_directory(waiter.lock_dir)
    read = type(owner).read_text

    def read_without_owner(path, *args, **kwargs):
        if path == owner:
            raise PermissionError("other writer owns this file")
        return read(path, *args, **kwargs)

    monkeypatch.setattr(type(owner), "read_text", read_without_owner)
    with pytest.raises(LockError):
        waiter.acquire()
    assert owner.is_file() and not waiter.broke_stale


def test_late_stale_reclaimer_cannot_evict_the_new_owner(empty_kb, monkeypatch):
    slow = KBWriteLock(empty_kb, timeout=0)
    slow.lock_dir.mkdir(parents=True)
    (slow.lock_dir / "owner.json").write_text('{"pid": 0}')
    _age_directory(slow.lock_dir)
    noticed, proceed = Event(), Event()
    is_stale = slow._is_stale

    def delay_after_observation():
        result = is_stale()
        if not noticed.is_set():
            assert result
            noticed.set()
            assert proceed.wait(10)
        return result

    monkeypatch.setattr(slow, "_is_stale", delay_after_observation)
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiter = pool.submit(slow.acquire)
        try:
            assert noticed.wait(10)
            with KBWriteLock(empty_kb) as winner:
                assert winner.broke_stale
                proceed.set()
                with pytest.raises(LockError):
                    waiter.result(timeout=10)
                assert not slow.broke_stale
                assert winner._owner_metadata()["pid"] == os.getpid()
        finally:
            proceed.set()


def test_slow_owner_publication_cannot_be_reclaimed(empty_kb, monkeypatch):
    publishing, proceed = Event(), Event()
    owner = KBWriteLock(empty_kb)
    write = locks.atomic_write_text

    def delayed_write(path, content):
        if not publishing.is_set():
            _age_directory(owner.lock_dir)
            publishing.set()
            assert proceed.wait(10)
        write(path, content)

    def publish_and_release():
        with owner:
            assert owner._owner_metadata()["pid"] == os.getpid()

    monkeypatch.setattr(locks, "atomic_write_text", delayed_write)
    with ThreadPoolExecutor(max_workers=1) as pool:
        writer = pool.submit(publish_and_release)
        try:
            assert publishing.wait(10)
            with pytest.raises(LockError):
                KBWriteLock(empty_kb, timeout=0).acquire()
        finally:
            proceed.set()
        writer.result(timeout=10)
    assert not owner.lock_dir.exists()


def test_retry_after_failed_lock_directory_cleanup(empty_kb, monkeypatch):
    owner = KBWriteLock(empty_kb)
    owner.acquire()
    with monkeypatch.context() as m:
        m.setattr(locks.shutil, "rmtree", Mock(side_effect=PermissionError("unavailable")))
        with pytest.raises(PermissionError):
            owner.release()
    owner.release()
    with KBWriteLock(empty_kb, timeout=0):
        assert owner.lock_dir.is_dir()


def test_threads_can_share_a_lock_instance_across_handoff(empty_kb, monkeypatch):
    lock = KBWriteLock(empty_kb, timeout=0)
    removed, proceed = Event(), Event()
    gate = locks._acquisition_gate

    @contextmanager
    def pause_after_removal(parent, *, wait=False):
        with gate(parent, wait=wait) as ready:
            yield ready
        if wait and not removed.is_set():
            removed.set()
            assert proceed.wait(10)

    def earlier_writer():
        with lock:
            assert lock.lock_dir.is_dir()

    monkeypatch.setattr(locks, "_acquisition_gate", pause_after_removal)
    with ThreadPoolExecutor(max_workers=1) as pool:
        earlier = pool.submit(earlier_writer)
        try:
            assert removed.wait(10)
            with lock:
                proceed.set()
                earlier.result(timeout=10)
                assert lock.lock_dir.is_dir()
        finally:
            proceed.set()
    assert not lock.lock_dir.exists()


def test_windows_ownership_gate_uses_a_nonblocking_byte_lock(tmp_path, monkeypatch):
    api = SimpleNamespace(
        LK_NBLCK=2,
        LK_UNLCK=0,
        locking=Mock(side_effect=[None, OSError(errno.EACCES, "busy"), None]),
    )
    monkeypatch.setitem(sys.modules, "msvcrt", api)
    monkeypatch.setattr(locks, "sys", SimpleNamespace(platform="win32"))
    with locks._acquisition_gate(tmp_path) as winner:
        assert winner
        with locks._acquisition_gate(tmp_path) as waiter:
            assert not waiter
    first, second, unlock = api.locking.call_args_list
    assert first.args[1:] == second.args[1:] == (api.LK_NBLCK, 1)
    assert first.args[0] != second.args[0]
    assert unlock.args == (first.args[0], api.LK_UNLCK, 1)
    for call in (first, second):
        with pytest.raises(OSError):
            os.fstat(call.args[0])


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX open-file-description locking")
def test_ownership_gate_releases_even_if_a_fork_inherits_the_descriptor(tmp_path, monkeypatch):
    open_fd = os.open
    inherited = []

    def duplicate_first_open(path, flags, *args):
        fd = open_fd(path, flags, *args)
        if not inherited:
            inherited.append(os.dup(fd))
        return fd

    monkeypatch.setattr(locks.os, "open", duplicate_first_open)
    try:
        with locks._acquisition_gate(tmp_path) as held:
            assert held
        with locks._acquisition_gate(tmp_path) as next_owner:
            assert next_owner
    finally:
        for fd in inherited:
            os.close(fd)


@pytest.mark.parametrize(
    ("state", "stale"),
    [
        ("running", False),
        ("exited", True),
        ("missing", True),
        ("denied", False),
        ("unknown", False),
    ],
)
def test_windows_owner_check_only_waits_on_a_process_handle(empty_kb, monkeypatch, state, stale):
    api = SimpleNamespace(
        SYNCHRONIZE=0x100000,
        WAIT_OBJECT_0=0,
        OpenProcess=Mock(return_value=123),
        WaitForSingleObject=Mock(return_value=258),
        CloseHandle=Mock(),
    )
    if state in ("missing", "denied"):
        error = OSError("unavailable test process")
        error.winerror = 87 if state == "missing" else 5
        api.OpenProcess.side_effect = error
    elif state == "unknown":
        api.WaitForSingleObject.side_effect = OSError("inconclusive")
    elif state == "exited":
        api.WaitForSingleObject.return_value = api.WAIT_OBJECT_0
    monkeypatch.setitem(sys.modules, "_winapi", api)
    monkeypatch.setattr(locks, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(locks.os, "kill", Mock(side_effect=AssertionError("unexpected signal")))
    owner = KBWriteLock(empty_kb)
    monkeypatch.setattr(owner, "_lock_age_seconds", lambda: 7200)
    monkeypatch.setattr(owner, "_owner_metadata", lambda: {"pid": 4321})
    assert owner._is_stale() is stale
    api.OpenProcess.assert_called_once_with(api.SYNCHRONIZE, False, 4321)
    if state in ("missing", "denied"):
        api.WaitForSingleObject.assert_not_called()
        api.CloseHandle.assert_not_called()
    else:
        api.WaitForSingleObject.assert_called_once_with(123, 0)
        api.CloseHandle.assert_called_once_with(123)
