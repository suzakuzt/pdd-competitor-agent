"""Reentrant, cross-process project gate for collection and verified backup.

The ordinary lock file is permanent. Ownership is the live OS lock, never a
timestamp or a stale-looking filename; this module never deletes another lock.
"""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import stat
import threading


class MaintenanceBusy(RuntimeError):
    """A live project operation already holds the maintenance gate."""


_registry_guard = threading.Lock()
_registry = {}


def _ordinary(path, *, directory=False):
    attributes = path.lstat()
    if (path.is_symlink() or getattr(attributes, 'st_file_attributes', 0)
            & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0)):
        raise OSError('Maintenance paths cannot be links or reparse points')
    if not (stat.S_ISDIR(attributes.st_mode) if directory else stat.S_ISREG(attributes.st_mode)):
        raise OSError('Maintenance path has an unexpected file type')
    return attributes


def _paths(project, *, create):
    project = Path(os.path.abspath(Path(project).expanduser()))
    for ancestor in reversed((project, *project.parents)):
        _ordinary(ancestor, directory=True)
    reports = project / 'reports'
    if create:
        reports.mkdir(exist_ok=True)
    if os.path.lexists(reports):
        _ordinary(reports, directory=True)
    return project, reports / '.project_maintenance.lock'


def _entry(project):
    key = os.path.normcase(str(project))
    with _registry_guard:
        return _registry.setdefault(key, {'lock': threading.RLock(), 'stream': None, 'depth': 0})


def _os_lock(stream, *, blocking):
    stream.seek(0)
    if os.name == 'nt':
        import msvcrt
        # LK_LOCK has a ten-second bound, so use explicit retry for a genuinely
        # blocking context. No lock file is removed to manufacture availability.
        while True:
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                if not blocking:
                    raise MaintenanceBusy('Project maintenance gate is occupied') from exc
                threading.Event().wait(0.05)
    else:
        import fcntl
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN):
                raise MaintenanceBusy('Project maintenance gate is occupied') from exc
            raise


def _os_unlock(stream):
    stream.seek(0)
    if os.name == 'nt':
        import msvcrt
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _open_lock(path, *, create):
    if os.path.lexists(path):
        _ordinary(path)
    flags = os.O_RDWR | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    if create:
        flags |= os.O_CREAT
    descriptor = os.open(path, flags, 0o600)
    try:
        attributes = os.fstat(descriptor)
        current = _ordinary(path)
        if (not stat.S_ISREG(attributes.st_mode) or attributes.st_nlink != 1
                or (attributes.st_dev, attributes.st_ino) != (current.st_dev, current.st_ino)):
            raise OSError('Maintenance lock must be one stable ordinary file')
        return os.fdopen(descriptor, 'r+b', buffering=0)
    except BaseException:
        os.close(descriptor)
        raise


@contextmanager
def maintenance_lock(project, blocking=True):
    """Hold the project gate, including nested contexts on the same thread."""
    if not isinstance(blocking, bool):
        raise TypeError('blocking must be a boolean')
    project, path = _paths(project, create=True)
    entry = _entry(project)
    if not entry['lock'].acquire(blocking=blocking):
        raise MaintenanceBusy('Project maintenance gate is occupied')
    try:
        if entry['depth'] == 0:
            stream = _open_lock(path, create=True)
            try:
                _os_lock(stream, blocking=blocking)
                current = _ordinary(path)
                opened = os.fstat(stream.fileno())
                if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
                    raise OSError('Maintenance lock changed while waiting')
                # Windows permits locking a byte beyond EOF. Initialize only
                # while holding that lock so parallel first use remains safe.
                if os.fstat(stream.fileno()).st_size == 0:
                    stream.write(b'\0')
                entry['stream'] = stream
            except BaseException:
                stream.close()
                raise
        entry['depth'] += 1
        try:
            yield
        finally:
            entry['depth'] -= 1
            if entry['depth'] == 0:
                stream, entry['stream'] = entry['stream'], None
                try:
                    _os_unlock(stream)
                finally:
                    stream.close()
    finally:
        entry['lock'].release()


def maintenance_status(project):
    """Probe availability without creating, truncating, or deleting a file."""
    project, path = _paths(project, create=False)
    entry = _entry(project)
    if not entry['lock'].acquire(blocking=False):
        return {'status': 'busy'}
    try:
        if entry['depth']:
            return {'status': 'busy'}
        if not os.path.lexists(path):
            return {'status': 'available'}
        with _open_lock(path, create=False) as stream:
            try:
                _os_lock(stream, blocking=False)
            except MaintenanceBusy:
                return {'status': 'busy'}
            try:
                current = _ordinary(path)
                opened = os.fstat(stream.fileno())
                if (opened.st_dev, opened.st_ino) != (current.st_dev, current.st_ino):
                    raise OSError('Maintenance lock changed while checking')
            finally:
                _os_unlock(stream)
        return {'status': 'available'}
    finally:
        entry['lock'].release()
