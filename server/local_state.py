"""Private, atomic snapshot storage outside the distributable workspace."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile

from core import DataError

MAX_BYTES = 15 * 1024 * 1024
META_FIELDS = {'title', 'url', 'captured_at', 'year', 'only_period', 'filename', 'api_source'}


class LocalState:
    def __init__(self, directory: Path):
        self.directory = directory
        self.path = directory / 'active_snapshot.json'

    def _check(self, create=False):
        if self.directory.is_symlink() or self.path.is_symlink():
            raise DataError('私有快照路径不能是符号链接。')
        if create:
            self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.directory.chmod(0o700)

    def save_snapshot(self, raw: bytes, metadata: dict):
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_BYTES:
            raise DataError('快照为空或超过 15 MB。')
        if not isinstance(metadata, dict) or set(metadata) - META_FIELDS:
            raise DataError('快照来源字段无效。')
        self._check(create=True)
        payload = dict(version=1, sha256=hashlib.sha256(raw).hexdigest(),
                       raw=base64.b64encode(raw).decode('ascii'), metadata=metadata)
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory, prefix='.snapshot-', delete=False) as f:
                temp_path = Path(f.name)
                os.fchmod(f.fileno(), 0o600)
                f.write(encoded)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, self.path)
        except OSError as exc:
            raise DataError('无法保存本地私有快照；当前数据未切换。') from exc
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()

    def load_snapshot(self):
        self._check()
        if not self.path.exists():
            return None
        try:
            if self.path.stat().st_size > MAX_BYTES * 2:
                raise ValueError()
            payload = json.loads(self.path.read_bytes())
            raw = base64.b64decode(payload['raw'], validate=True)
            metadata = payload['metadata']
            if (payload['version'] != 1 or not 0 < len(raw) <= MAX_BYTES or
                    hashlib.sha256(raw).hexdigest() != payload['sha256'] or
                    not isinstance(metadata, dict) or set(metadata) - META_FIELDS):
                raise ValueError()
            return raw, metadata
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise DataError('已保存的真实快照校验失败；不会改用演示数字。') from exc

    def clear_active(self):
        self._check()
        # Keep a recoverable private copy when the user switches data sources.
        if self.path.exists():
            backup = self.directory / 'previous_snapshot.json'
            if backup.is_symlink():
                raise DataError('私有备份路径不能是符号链接。')
            os.replace(self.path, backup)
