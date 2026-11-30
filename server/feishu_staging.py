"""Immutable private API-read staging, separate from the active application data.

This module performs no network requests, reads no credentials and imports no
application state. Only an explicit save writes a new, randomly named stage.
"""
from __future__ import annotations

from datetime import datetime, timezone
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
from typing import Iterable
import unicodedata
import uuid


MAX_BYTES = 20 * 1024 * 1024
MAX_MANIFEST_BYTES = 4096
MANIFEST_FIELDS = {'schemaVersion', 'runId', 'createdAt', 'payloadFile', 'sha256', 'bytes'}
FILES = {'payload.json', 'manifest.json'}
_MESSAGES = {
    'invalid_directory': '暂存目录配置无效。',
    'forbidden_directory': '暂存目录不能位于项目、云同步或其他禁止目录中。',
    'unsafe_path': '暂存路径含符号链接或不安全的文件类型。',
    'ownership_mismatch': '暂存目录或文件不属于当前用户。',
    'insecure_permissions': '暂存目录或文件权限不符合私有存储要求。',
    'invalid_payload': '暂存内容须为有限值组成的有效JSON对象。',
    'invalid_secrets': '凭据检查参数无效。',
    'size_limit': '暂存内容超过本地大小上限。',
    'credential_reflection': '响应包含所提供的凭据，已拒绝写入暂存。',
    'stage_exists': '暂存编号已存在，未覆盖已有记录。',
    'invalid_run_id': '暂存编号无效。',
    'not_found': '指定暂存不存在。',
    'corrupt_stage': '暂存结构或校验失败。',
    'storage_failure': '私有暂存读写失败。',
}


class StagingError(Exception):
    """A controlled category and message; never includes a raw exception or path."""
    def __init__(self, category: str):
        self.category = category if category in _MESSAGES else 'storage_failure'
        super().__init__(_MESSAGES[self.category])


def _fail(category):
    raise StagingError(category) from None


def _absolute(path):
    if not isinstance(path, Path) or not path.is_absolute() or '..' in path.parts:
        _fail('invalid_directory')
    return Path(os.path.abspath(path))


def _comparison_parts(path):
    # APFS commonly ignores case and treats composed/decomposed Unicode names
    # as equivalent. Be conservative on every platform rather than permitting
    # a cloud/project path through an alternate spelling on macOS.
    return tuple(unicodedata.normalize('NFC', unicodedata.normalize('NFC', part).casefold())
                 for part in path.parts)


def _json_shape(value, depth=0):
    if depth > 64:
        _fail('invalid_payload')
    if value is None or type(value) in (bool, int):
        return
    if type(value) is str:
        if len(value) > MAX_BYTES:
            _fail('size_limit')
        return
    if type(value) is float:
        if not math.isfinite(value):
            _fail('invalid_payload')
        return
    if type(value) is list:
        for item in value:
            _json_shape(item, depth + 1)
        return
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                _fail('invalid_payload')
            _json_shape(key, depth + 1)
            _json_shape(item, depth + 1)
        return
    _fail('invalid_payload')


def _serialize(payload):
    if type(payload) is not dict:
        _fail('invalid_payload')
    try:
        _json_shape(payload)
        encoder = json.JSONEncoder(ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))
        parts, size = [], 0
        for fragment in encoder.iterencode(payload):
            part = fragment.encode('utf-8')
            size += len(part)
            if size > MAX_BYTES:
                _fail('size_limit')
            parts.append(part)
        return b''.join(parts)
    except StagingError:
        raise
    except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError):
        _fail('invalid_payload')


def _reject_credentials(encoded, secrets):
    if isinstance(secrets, (str, bytes)):
        _fail('invalid_secrets')
    try:
        for secret in secrets:
            if not isinstance(secret, str):
                _fail('invalid_secrets')
            if not secret:
                continue
            literal = secret.encode('utf-8')
            escaped = json.dumps(secret, ensure_ascii=False)[1:-1].encode('utf-8')
            if literal in encoded or escaped in encoded:
                _fail('credential_reflection')
    except StagingError:
        raise
    except (TypeError, ValueError, UnicodeError):
        _fail('invalid_secrets')


def _strict_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError()


def _decode(encoded):
    try:
        value = json.loads(encoded.decode('utf-8'), object_pairs_hook=_strict_pairs,
                           parse_constant=_invalid_constant)
        if type(value) is not dict:
            _fail('corrupt_stage')
        _json_shape(value)
        return value
    except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError, StagingError):
        _fail('corrupt_stage')


class FeishuStagingStore:
    """Store new stages under an explicitly supplied, non-synced private root.

    Existing stage directories are immutable. Directory traversal uses open
    directory descriptors and O_NOFOLLOW, including every ancestor component.
    System-owned ancestors such as /private/tmp are permitted; the configured
    root and all stage contents must belong to the current user.
    """
    def __init__(self, directory: Path, *, forbidden_roots: Iterable[Path] = ()):
        self.directory = _absolute(directory)
        defaults = (Path(__file__).resolve().parents[1],
                    Path.home() / 'Library' / 'Mobile Documents' / 'com~apple~CloudDocs',
                    Path.home() / 'Library' / 'CloudStorage')
        try:
            forbidden = tuple(_absolute(path) for path in (*defaults, *forbidden_roots))
        except (TypeError, ValueError):
            _fail('invalid_directory')
        self._forbidden_roots = forbidden
        configured = _comparison_parts(self.directory)
        if any(configured[:len(parts)] == parts
               for parts in (_comparison_parts(path) for path in forbidden)):
            _fail('forbidden_directory')

    def _forbidden_identities(self):
        # This checks directory metadata only, never reads forbidden contents.
        # Identity checks also cover filesystem aliases such as APFS firmlinks
        # and explicitly supplied forbidden roots which are symlinks.
        identities = set()
        for path in self._forbidden_roots:
            try:
                observed = os.stat(path)
            except OSError:
                continue
            if stat.S_ISDIR(observed.st_mode):
                identities.add((observed.st_dev, observed.st_ino))
        return identities

    @staticmethod
    def _owned_private(fd, mode, *, regular=False):
        observed = os.fstat(fd)
        if observed.st_uid != os.getuid():
            _fail('ownership_mismatch')
        if (regular and (not stat.S_ISREG(observed.st_mode) or observed.st_nlink != 1)) or (not regular and not stat.S_ISDIR(observed.st_mode)):
            _fail('unsafe_path')
        if stat.S_IMODE(observed.st_mode) != mode:
            _fail('insecure_permissions')
        return observed

    def _open_root(self, create=False):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        current = None
        try:
            forbidden_identities = self._forbidden_identities()
            current = os.open(self.directory.anchor, flags)
            for component in self.directory.parts[1:]:
                created = False
                child = None
                try:
                    try:
                        child = os.open(component, flags, dir_fd=current)
                    except FileNotFoundError:
                        if not create:
                            _fail('not_found')
                        try:
                            os.mkdir(component, 0o700, dir_fd=current)
                            created = True
                        except FileExistsError:
                            pass
                        child = os.open(component, flags, dir_fd=current)
                    observed = os.fstat(child)
                    if (observed.st_dev, observed.st_ino) in forbidden_identities:
                        _fail('forbidden_directory')
                    if created:
                        if observed.st_uid != os.getuid():
                            _fail('ownership_mismatch')
                        os.fchmod(child, 0o700)
                except BaseException:
                    if child is not None:
                        os.close(child)
                    raise
                os.close(current)
                current = child
            self._owned_private(current, 0o700)
            result, current = current, None
            return result
        except StagingError:
            raise
        except OSError as error:
            _fail('unsafe_path' if error.errno in (errno.ELOOP, errno.ENOTDIR) else 'storage_failure')
        finally:
            if current is not None:
                os.close(current)

    @staticmethod
    def _write_file(directory_fd, name, encoded):
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                     0o600, dir_fd=directory_fd)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, 'wb', closefd=False) as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(fd)
        finally:
            os.close(fd)

    @staticmethod
    def _cleanup(directory_fd, stage_fd, name):
        if stage_fd is not None:
            for filename in FILES:
                try:
                    os.unlink(filename, dir_fd=stage_fd)
                except OSError:
                    pass
        if name is not None:
            try:
                os.rmdir(name, dir_fd=directory_fd)
            except OSError:
                pass

    def save(self, payload: dict, *, secrets: Iterable[str] = ()) -> dict:
        # Credential rejection and serialization happen before any disk mutation.
        encoded = _serialize(payload)
        _reject_credentials(encoded, secrets)
        run_id = str(uuid.uuid4())
        manifest = dict(schemaVersion=1, runId=run_id,
                        createdAt=datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
                        payloadFile='payload.json', sha256=hashlib.sha256(encoded).hexdigest(), bytes=len(encoded))
        manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode('ascii')
        root_fd = stage_fd = None
        temporary_name = final_name = reservation_name = None
        completed = False
        try:
            root_fd = self._open_root(create=True)
            try:
                os.stat(run_id, dir_fd=root_fd, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                _fail('stage_exists')
            candidate_name = '.stage-' + run_id
            try:
                os.mkdir(candidate_name, 0o700, dir_fd=root_fd)
            except FileExistsError:
                _fail('stage_exists')
            temporary_name = candidate_name
            stage_fd = os.open(temporary_name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            os.fchmod(stage_fd, 0o700)
            self._owned_private(stage_fd, 0o700)
            self._write_file(stage_fd, 'payload.json', encoded)
            self._write_file(stage_fd, 'manifest.json', manifest_bytes)
            os.fsync(stage_fd)
            # Reserve the final name exclusively. Atomic rename replaces only
            # this newly created empty reservation, never an earlier stage.
            try:
                os.mkdir(run_id, 0o700, dir_fd=root_fd)
            except FileExistsError:
                _fail('stage_exists')
            reservation_name = run_id
            os.rename(temporary_name, run_id, src_dir_fd=root_fd, dst_dir_fd=root_fd)
            temporary_name, final_name, reservation_name = None, run_id, None
            os.fsync(root_fd)
            completed = True
            return manifest
        except StagingError:
            raise
        except OSError:
            _fail('storage_failure')
        finally:
            if not completed and root_fd is not None:
                self._cleanup(root_fd, stage_fd, temporary_name or final_name)
                if reservation_name is not None:
                    self._cleanup(root_fd, None, reservation_name)
            if stage_fd is not None:
                os.close(stage_fd)
            if root_fd is not None:
                os.close(root_fd)

    @staticmethod
    def _read_file(stage_fd, name, limit):
        fd = None
        try:
            # Nonblocking open prevents a substituted FIFO from hanging before
            # the regular-file check; it has no effect on ordinary JSON files.
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=stage_fd)
            before = FeishuStagingStore._owned_private(fd, 0o600, regular=True)
            if not 0 < before.st_size <= limit:
                _fail('corrupt_stage')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                encoded = stream.read(limit + 1)
            after = os.fstat(fd)
            if (len(encoded) != before.st_size or len(encoded) > limit or
                    (before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
                    (after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
                _fail('corrupt_stage')
            return encoded
        except StagingError:
            raise
        except OSError as error:
            _fail('unsafe_path' if error.errno in (errno.ELOOP, errno.ENOTDIR) else 'corrupt_stage')
        finally:
            if fd is not None:
                os.close(fd)

    def load(self, run_id: str) -> dict:
        if not isinstance(run_id, str):
            _fail('invalid_run_id')
        try:
            parsed = uuid.UUID(run_id)
            if str(parsed) != run_id or parsed.version != 4:
                _fail('invalid_run_id')
        except (ValueError, TypeError, AttributeError):
            _fail('invalid_run_id')
        root_fd = stage_fd = None
        try:
            root_fd = self._open_root()
            try:
                stage_fd = os.open(run_id, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            except FileNotFoundError:
                _fail('not_found')
            self._owned_private(stage_fd, 0o700)
            if set(os.listdir(stage_fd)) != FILES:
                _fail('corrupt_stage')
            manifest = _decode(self._read_file(stage_fd, 'manifest.json', MAX_MANIFEST_BYTES))
            if (set(manifest) != MANIFEST_FIELDS or type(manifest['schemaVersion']) is not int or manifest['schemaVersion'] != 1
                    or manifest['runId'] != run_id or manifest['payloadFile'] != 'payload.json'
                    or type(manifest['bytes']) is not int or not 0 < manifest['bytes'] <= MAX_BYTES
                    or not isinstance(manifest['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', manifest['sha256'])
                    or not isinstance(manifest['createdAt'], str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z', manifest['createdAt'])):
                _fail('corrupt_stage')
            try:
                datetime.fromisoformat(manifest['createdAt'].replace('Z', '+00:00'))
            except ValueError:
                _fail('corrupt_stage')
            encoded = self._read_file(stage_fd, 'payload.json', MAX_BYTES)
            if len(encoded) != manifest['bytes'] or hashlib.sha256(encoded).hexdigest() != manifest['sha256']:
                _fail('corrupt_stage')
            return _decode(encoded)
        except StagingError:
            raise
        except OSError as error:
            _fail('unsafe_path' if error.errno in (errno.ELOOP, errno.ENOTDIR) else 'storage_failure')
        finally:
            if stage_fd is not None:
                os.close(stage_fd)
            if root_fd is not None:
                os.close(root_fd)
