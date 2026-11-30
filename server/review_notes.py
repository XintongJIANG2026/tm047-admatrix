"""Private human review notes, independent of analytical data and approval.

Only caller-supplied in-memory datasets and server-produced evidence are used.
No API, credential, raw snapshot or active-dataset file is opened here.
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timezone
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import unicodedata
import uuid

try:
    import fcntl
except ImportError:  # Writes require a real cross-process lock.
    fcntl = None

from core import DataError
from diagnostics import diagnostics
from feishu_staging import FeishuStagingStore, StagingError


MAX_ITEMS = 500
MAX_BYTES = 4 * 1024 * 1024
SCHEMA_VERSION = '1.0'
FILENAME = 'review_notes.json'
LOCK_FILENAME = 'review_notes.lock'
FIELD_LIMITS = dict(explanation=2000, nextStep=1000, outcome=2000,
                    evidenceNote=2000, owner=120, dueDate=10)
FIELD_NAMES = {'status', *FIELD_LIMITS}
STATUSES = {'open', 'waiting', 'documented'}
SCOPE_FIELDS = {'start', 'end', 'channel', 'product'}
_MESSAGES = {
    'invalid_directory': '核对记录目录配置无效。',
    'forbidden_directory': '核对记录不能位于项目、云同步或其他禁止目录中。',
    'unsafe_path': '核对记录路径含不安全的文件类型或链接。',
    'ownership_mismatch': '核对记录目录或文件不属于当前用户。',
    'insecure_permissions': '核对记录目录或文件权限不符合私有存储要求。',
    'invalid_payload': '核对记录请求字段或文字格式无效。',
    'invalid_fields': '核对字段无效、过长或结论缺少记录依据。',
    'invalid_context': '核对记录的数据或筛选范围无效。',
    'stale_dataset': '核对记录请求的数据版本已变化，请刷新后重试。',
    'invalid_target': '指定核对目标不在当前服务端证据中。',
    'audit_unavailable': '当前没有匹配版本的完整采集核验，不能关联该来源目标。',
    'revision_conflict': '核对记录已被更新，请刷新后重新核对。',
    'idempotency_conflict': '此新建编号已用于不同内容，请保留原草案或新建事项。',
    'stale_note': '旧数据版本的核对记录只读，不能作为当前版本继续更新。',
    'wrong_scope': '核对记录不属于当前筛选范围，请回到原范围后更新。',
    'not_found': '指定核对记录不存在。',
    'item_limit': '本机核对记录已达到500条上限。',
    'size_limit': '本机核对记录超过4MiB大小上限。',
    'corrupt_store': '本机核对记录结构无效，已停止读取和写入。',
    'locking_unavailable': '本机不支持所需的文件锁，未写入核对记录。',
    'platform_unavailable': '本机平台暂不支持所需的私有文件防护，核对记录功能不可用。',
    'storage_failure': '本机核对记录读写失败，未回显私有路径。',
}
_LOCKS = {}
_LOCKS_GUARD = threading.Lock()


class ReviewNotesError(DataError):
    """Fixed categories/messages suitable for a local HTTP error response."""
    def __init__(self, category):
        self.category = category if category in _MESSAGES else 'storage_failure'
        super().__init__(_MESSAGES[self.category])


def _fail(category):
    raise ReviewNotesError(category) from None


def _supports_private_io():
    return (all(type(getattr(os, name, None)) is int for name in ('O_DIRECTORY', 'O_NOFOLLOW', 'O_NONBLOCK'))
            and all(function in os.supports_dir_fd for function in (os.open, os.stat, os.mkdir, os.unlink))
            and os.stat in os.supports_follow_symlinks)


def _known_cloud_path(path):
    providers = {'dropbox', 'google drive', 'googledrive', 'icloud drive', 'synology drive', 'synologydrive'}
    parts = [unicodedata.normalize('NFC', part).casefold() for part in path.parts]
    return any(part in providers or part.startswith(('onedrive', 'googledrive-', 'dropbox-')) for part in parts)


def _text(value, limit, *, required=False, category='invalid_payload'):
    if (type(value) is not str or len(value) > limit
            or any(ord(character) < 32 and character not in '\t\n\r' for character in value)
            or '\x7f' in value or any(0xD800 <= ord(character) <= 0xDFFF for character in value)):
        _fail(category)
    value = value.strip()
    if required and not value:
        _fail(category)
    return value


def _iso_date(value, *, optional=False, category='invalid_payload'):
    if optional and value == '':
        return value
    if type(value) is not str or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        _fail(category)
    try:
        date.fromisoformat(value)
    except ValueError:
        _fail(category)
    return value


def _uuid(value, *, category='invalid_payload'):
    try:
        parsed = uuid.UUID(value) if type(value) is str else None
    except (ValueError, AttributeError):
        parsed = None
    if parsed is None or parsed.version != 4 or str(parsed) != value:
        _fail(category)
    return value


def _scope(value, *, category='invalid_context'):
    if type(value) is not dict or set(value) - SCOPE_FIELDS:
        _fail(category)
    result = {}
    for key, raw in value.items():
        text = _text(raw, 120, category=category)
        if not text:
            continue
        result[key] = _iso_date(text, category=category) if key in ('start', 'end') else text
    return result


def _fields(value, existing=None):
    if type(value) is not dict or set(value) - FIELD_NAMES:
        _fail('invalid_fields')
    result = dict(existing) if existing is not None else dict(status='open', **{key: '' for key in FIELD_LIMITS})
    for key, raw in value.items():
        if key == 'status':
            if type(raw) is not str or raw not in STATUSES:
                _fail('invalid_fields')
            result[key] = raw
        else:
            result[key] = _text(raw, FIELD_LIMITS[key], category='invalid_fields')
    _iso_date(result['dueDate'], optional=True, category='invalid_fields')
    if result['status'] == 'documented' and (not result['outcome'] or not result['evidenceNote']):
        _fail('invalid_fields')
    return result


def _source_rows(value, *, category='invalid_target'):
    if (type(value) is not list or len(value) > 100000
            or any(type(item) is not int or item < 2 for item in value)
            or value != sorted(set(value))):
        _fail(category)
    return list(value)


def _finite_shape(value, depth=0):
    if depth > 32:
        raise ValueError()
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) is list:
        for item in value:
            _finite_shape(item, depth + 1)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for item in value.values():
            _finite_shape(item, depth + 1)
        return
    raise ValueError()


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError()


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _timestamp(value, *, category='corrupt_store'):
    if type(value) is not str or len(value) > 40 or not value.endswith('Z'):
        _fail(category)
    try:
        observed = datetime.fromisoformat(value[:-1] + '+00:00')
    except ValueError:
        _fail(category)
    if observed.tzinfo != timezone.utc:
        _fail(category)
    return observed


def _now(after=None):
    observed = datetime.now(timezone.utc)
    if after is not None:
        observed = max(observed, _timestamp(after))
    return observed.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def _validate_note(note):
    keys = {'id', 'revision', 'createdAt', 'updatedAt', 'context', 'target', 'fields', 'createFingerprint'}
    if type(note) is not dict or set(note) != keys:
        _fail('corrupt_store')
    _uuid(note['id'], category='corrupt_store')
    if type(note['revision']) is not int or not 1 <= note['revision'] <= 2**53 - 1:
        _fail('corrupt_store')
    if _timestamp(note['updatedAt']) < _timestamp(note['createdAt']):
        _fail('corrupt_store')
    if type(note['createFingerprint']) is not str or not re.fullmatch(r'[0-9a-f]{64}', note['createFingerprint']):
        _fail('corrupt_store')
    context = note['context']
    if type(context) is not dict or set(context) != {'datasetId', 'source', 'scope', 'dateRange'}:
        _fail('corrupt_store')
    _text(context['datasetId'], 128, required=True, category='corrupt_store')
    _text(context['source'], 40, required=True, category='corrupt_store')
    if _scope(context['scope'], category='corrupt_store') != context['scope']:
        _fail('corrupt_store')
    bounds = context['dateRange']
    if type(bounds) is not list or len(bounds) not in (0, 2):
        _fail('corrupt_store')
    for bound in bounds:
        _iso_date(bound, category='corrupt_store')
    if bounds and bounds[0] > bounds[1]:
        _fail('corrupt_store')
    target = note['target']
    base = {'kind', 'key', 'title', 'description', 'sourceRows'}
    if type(target) is not dict or target.get('kind') not in {'manual', 'diagnostic', 'source'}:
        _fail('corrupt_store')
    expected = base | ({'periodStart', 'periodEnd', 'tool'} if target['kind'] == 'source' else set())
    if set(target) != expected:
        _fail('corrupt_store')
    for key, limit in [('key', 512), ('title', 500), ('description', 4000)]:
        _text(target[key], limit, required=True, category='corrupt_store')
    _source_rows(target['sourceRows'], category='corrupt_store')
    if target['kind'] == 'manual' and target['sourceRows']:
        _fail('corrupt_store')
    if target['kind'] == 'manual':
        _text(target['title'], 180, required=True, category='corrupt_store')
    if target['kind'] == 'source':
        _iso_date(target['periodStart'], category='corrupt_store')
        _iso_date(target['periodEnd'], category='corrupt_store')
        if target['periodStart'] > target['periodEnd']:
            _fail('corrupt_store')
        _text(target['tool'], 120, required=True, category='corrupt_store')
    if type(note['fields']) is not dict or set(note['fields']) != FIELD_NAMES or _fields(note['fields']) != note['fields']:
        _fail('corrupt_store')


class ReviewNotesStore:
    """Version-bound human notes stored only in an explicit private directory.

    Source rows are evidence references, never accounting verification or an
    execution approval. Same-version scope uses exact normalized filter equality.
    Old-version records remain visible through include_other and are read-only.
    """
    def __init__(self, directory: Path, *, forbidden_roots=()):
        try:
            self._paths = FeishuStagingStore(directory, forbidden_roots=forbidden_roots)
        except StagingError as error:
            _fail(error.category)
        self.directory = self._paths.directory
        if _known_cloud_path(self.directory):
            _fail('forbidden_directory')
        with _LOCKS_GUARD:
            self._lock = _LOCKS.setdefault(str(self.directory), threading.RLock())

    def _open_root(self, *, create=False):
        if not _supports_private_io():
            _fail('platform_unavailable')
        try:
            return self._paths._open_root(create=create)
        except StagingError as error:
            if error.category == 'not_found' and not create:
                return None
            _fail(error.category)

    @staticmethod
    def _safe_file(fd):
        observed = os.fstat(fd)
        if not stat.S_ISREG(observed.st_mode) or observed.st_nlink != 1:
            _fail('unsafe_path')
        if observed.st_uid != os.getuid():
            _fail('ownership_mismatch')
        if stat.S_IMODE(observed.st_mode) != 0o600:
            _fail('insecure_permissions')
        return observed

    @staticmethod
    def _io_error(error):
        _fail('unsafe_path' if error.errno in (errno.ELOOP, errno.ENOTDIR) else 'storage_failure')

    def _load(self, directory_fd):
        self._check_existing_lock(directory_fd)
        try:
            fd = os.open(FILENAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        except FileNotFoundError:
            return [], None
        except OSError as error:
            self._io_error(error)
        try:
            observed = self._safe_file(fd)
            if observed.st_size > MAX_BYTES:
                _fail('size_limit')
            with os.fdopen(fd, 'rb', closefd=False) as stream:
                encoded = stream.read(MAX_BYTES + 1)
            if len(encoded) > MAX_BYTES:
                _fail('size_limit')
            try:
                document = json.loads(encoded.decode('utf-8'), object_pairs_hook=_unique_pairs,
                                      parse_constant=_invalid_constant)
                _finite_shape(document)
                if (type(document) is not dict or set(document) != {'schemaVersion', 'items'}
                        or document['schemaVersion'] != SCHEMA_VERSION or type(document['items']) is not list
                        or len(document['items']) > MAX_ITEMS):
                    _fail('corrupt_store')
                for note in document['items']:
                    _validate_note(note)
                if len({note['id'] for note in document['items']}) != len(document['items']):
                    _fail('corrupt_store')
            except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError, ReviewNotesError):
                _fail('corrupt_store')
            return document['items'], observed
        except OSError as error:
            self._io_error(error)
        finally:
            os.close(fd)

    def _check_existing_lock(self, directory_fd):
        try:
            fd = os.open(LOCK_FILENAME, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        except FileNotFoundError:
            return
        except OSError as error:
            self._io_error(error)
        try:
            self._safe_file(fd)
        finally:
            os.close(fd)

    def _file_lock(self, directory_fd):
        if fcntl is None:
            _fail('locking_unavailable')
        fd, created = None, False
        try:
            try:
                fd = os.open(LOCK_FILENAME, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            except FileNotFoundError:
                try:
                    fd = os.open(LOCK_FILENAME, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 0o600, dir_fd=directory_fd)
                    created = True
                except FileExistsError:
                    fd = os.open(LOCK_FILENAME, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
            if created:
                os.fchmod(fd, 0o600)
            self._safe_file(fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
            return fd
        except ReviewNotesError:
            if fd is not None:
                os.close(fd)
            raise
        except OSError as error:
            if fd is not None:
                os.close(fd)
            self._io_error(error)

    def _save(self, directory_fd, items, expected):
        try:
            encoded = _canonical(dict(schemaVersion=SCHEMA_VERSION, items=items))
        except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError):
            _fail('invalid_payload')
        if len(encoded) > MAX_BYTES:
            _fail('size_limit')
        temporary, fd = '.review_notes-' + uuid.uuid4().hex + '.tmp', None
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory_fd)
            os.fchmod(fd, 0o600)
            self._safe_file(fd)
            with os.fdopen(fd, 'wb', closefd=False) as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(fd)
            try:
                present = os.stat(FILENAME, dir_fd=directory_fd, follow_symlinks=False)
            except FileNotFoundError:
                present = None
            if present is not None:
                if not stat.S_ISREG(present.st_mode) or present.st_nlink != 1:
                    _fail('unsafe_path')
                if present.st_uid != os.getuid():
                    _fail('ownership_mismatch')
                if stat.S_IMODE(present.st_mode) != 0o600:
                    _fail('insecure_permissions')
            identity = lambda value: None if value is None else (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
            if identity(present) != identity(expected):
                _fail('revision_conflict')
            os.replace(temporary, FILENAME, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
            os.fsync(directory_fd)
        except OSError as error:
            self._io_error(error)
        finally:
            if fd is not None:
                os.close(fd)
            try:
                os.unlink(temporary, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
            except OSError:
                pass

    @staticmethod
    def _context(data, filters=None):
        filters = _scope({} if filters is None else filters)
        try:
            view = data.filtered(filters)
            summary = view.summary()
        except (DataError, AttributeError, TypeError, ValueError):
            _fail('invalid_context')
        context = dict(datasetId=_text(view.dataset_id, 128, required=True, category='invalid_context'),
                       source=_text(view.source, 40, required=True, category='invalid_context'),
                       scope=_scope(view.scope), dateRange=copy.deepcopy(summary.get('dateRange', [])))
        return view, context

    @staticmethod
    def _current_id(data, value):
        if type(value) is not str or value != data.dataset_id:
            _fail('stale_dataset')

    @staticmethod
    def _public(note, context):
        result = copy.deepcopy({key: value for key, value in note.items() if key != 'createFingerprint'})
        result['currentVersion'] = (note['context']['datasetId'] == context['datasetId']
                                    and note['context']['source'] == context['source'])
        result['inCurrentScope'] = result['currentVersion'] and note['context']['scope'] == context['scope']
        return result

    @staticmethod
    def _target(data, view, requested, audit):
        if type(requested) is not dict:
            _fail('invalid_target')
        kind = requested.get('kind')
        if kind == 'manual' and set(requested) == {'kind', 'title'}:
            title = _text(requested['title'], 180, required=True, category='invalid_target')
            return dict(kind=kind, key='manual:' + hashlib.sha256(title.encode('utf-8')).hexdigest()[:16],
                        title=title, description='人工核对事项；所记结论不代表源表已审计、经营审批或执行授权。', sourceRows=[])
        if kind == 'diagnostic' and set(requested) == {'kind', 'findingId'}:
            identifier = _text(requested['findingId'], 120, required=True, category='invalid_target')
            try:
                finding = next((item for item in diagnostics(view)['findings'] if item['id'] == identifier), None)
            except (DataError, TypeError, ValueError):
                _fail('invalid_target')
            if finding is None:
                _fail('invalid_target')
            return dict(kind=kind, key='diagnostic:' + identifier, title=finding['title'],
                        description=finding['text'], sourceRows=_source_rows(finding['evidence']['sourceRows']))
        if kind == 'source' and set(requested) == {'kind', 'periodStart', 'periodEnd', 'tool'}:
            start, end = (_iso_date(requested[key], category='invalid_target') for key in ('periodStart', 'periodEnd'))
            tool = _text(requested['tool'], 120, required=True, category='invalid_target')
            provenance = getattr(data, 'provenance', {})
            if (data.source != 'feishu_snapshot' or type(audit) is not dict
                    or audit.get('kind') != 'snapshot_structure_review' or audit.get('datasetId') != data.dataset_id
                    or audit.get('rawSha256') != provenance.get('rawFileSha256')
                    or audit.get('activeSourceRows') != sorted(provenance.get('sourceRows', []))
                    or type(audit.get('rows')) is not list or type(audit.get('matrix')) is not list
                    or type(audit.get('counts')) is not dict
                    or audit['counts'].get('dataRows') != len(audit['rows'])
                    or audit['counts'].get('capturedRows') != len(audit['rows']) + 1):
                _fail('audit_unavailable')
            periods = [item for item in audit['matrix'] if item.get('period', {}).get('start') == start
                       and item.get('period', {}).get('end') == end]
            if len(periods) != 1:
                _fail('invalid_target')
            cells = [item for item in periods[0].get('tools', []) if item.get('tool') == tool]
            if len(cells) != 1 or cells[0].get('status') not in {'present', 'not_present'}:
                _fail('invalid_target')
            identifiers = _source_rows(cells[0].get('sourceRows'))
            matching = [item['sourceRow'] for item in audit['rows']
                        if item.get('rowKind') == 'tool_detail' and item.get('tool') == tool
                        and type(item.get('period')) is dict
                        and item.get('period', {}).get('start') == start and item.get('period', {}).get('end') == end]
            present = cells[0]['status'] == 'present'
            if identifiers != sorted(matching) or (present and not identifiers) or (not present and identifiers):
                _fail('invalid_target')
            if present:
                description = ('同期间同工具存在重复候选，整组保留待人工核对。' if cells[0].get('duplicateCandidate') else '')
                description += '采集来源仅作为核对依据；未纳入计算的历史保持未核验，不代表可计算、已审计或已审批。'
            else:
                description = '本次采集选区未出现对应行，不表示未投放或零值；经营计算未改变。'
            return dict(kind=kind, key=f'source:{start}:{end}:{tool}', title=f'{tool} · {start} – {end}',
                        description=description, sourceRows=identifiers, periodStart=start, periodEnd=end, tool=tool)
        _fail('invalid_target')

    def list(self, data, filters=None, include_other=False):
        if type(include_other) is not bool:
            _fail('invalid_payload')
        _, context = self._context(data, filters)
        with self._lock:
            root = self._open_root()
            if root is None:
                items = []
            else:
                try:
                    items, _ = self._load(root)
                finally:
                    os.close(root)
        public = [self._public(note, context) for note in items]
        counts = dict(currentScope=sum(note['inCurrentScope'] for note in public),
                      currentVersion=sum(note['currentVersion'] for note in public),
                      otherVersions=sum(not note['currentVersion'] for note in public), total=len(public))
        public = sorted((note for note in public if include_other or note['inCurrentScope']),
                        key=lambda note: (note['updatedAt'], note['id']), reverse=True)
        return dict(datasetId=context['datasetId'], source=context['source'], scope=context['scope'],
                    items=public, counts=counts, storage='local_private', maxItems=MAX_ITEMS)

    def revenue_disclosure_memory(self, data, filters, answer):
        """Surface reviewed, source-linked reflections after computing a fresh answer."""
        plan = answer.get('queryPlan') or {}
        if (plan.get('status'), plan.get('intent'), plan.get('metric')) != ('ready', 'missing', 'revenue'):
            return []
        rows = {row for group in answer['table'] for row in group.get('sourceRows', [])}
        if not rows:
            return []
        visible = []
        for note in self.list(data, filters)['items']:
            target, fields = note['target'], note['fields']
            linked = target['sourceRows']
            if (fields['status'] == 'documented' and target['key'] == 'diagnostic:revenue_disclosure'
                    and linked and rows.issuperset(linked)):
                visible.append(dict(id=note['id'], revision=note['revision'], sourceRows=linked,
                                    outcome=fields['outcome'], evidenceNote=fields['evidenceNote']))
                if len(visible) == 3:
                    break
        return visible

    def create(self, data, payload, audit=None):
        if type(payload) is not dict or set(payload) != {'requestId', 'datasetId', 'filters', 'target', 'fields'}:
            _fail('invalid_payload')
        self._current_id(data, payload['datasetId'])
        identifier = _uuid(payload['requestId'])
        view, context = self._context(data, payload['filters'])
        target = self._target(data, view, payload['target'], audit)
        fields = _fields(payload['fields'])
        fingerprint = hashlib.sha256(_canonical(dict(datasetId=context['datasetId'], source=context['source'],
                                                      scope=context['scope'], target=target, fields=fields))).hexdigest()
        with self._lock:
            root, lock = self._open_root(create=True), None
            try:
                lock = self._file_lock(root)
                items, observed = self._load(root)
                existing = next((note for note in items if note['id'] == identifier), None)
                if existing is not None:
                    if existing['createFingerprint'] != fingerprint:
                        _fail('idempotency_conflict')
                    return self._public(existing, context)
                if len(items) >= MAX_ITEMS:
                    _fail('item_limit')
                timestamp = _now()
                note = dict(id=identifier, revision=1, createdAt=timestamp, updatedAt=timestamp,
                            context=context, target=target, fields=fields, createFingerprint=fingerprint)
                _validate_note(note)
                self._save(root, [*items, note], observed)
                return self._public(note, context)
            finally:
                if lock is not None:
                    os.close(lock)
                os.close(root)

    def update(self, data, payload):
        required = {'datasetId', 'id', 'expectedRevision', 'fields'}
        if type(payload) is not dict or not required <= set(payload) or set(payload) - (required | {'filters'}):
            _fail('invalid_payload')
        self._current_id(data, payload['datasetId'])
        identifier = _uuid(payload['id'])
        revision = payload['expectedRevision']
        if type(revision) is not int or not 1 <= revision < 2**53 - 1:
            _fail('invalid_payload')
        _, current = self._context(data, payload.get('filters', {}))
        with self._lock:
            root = self._open_root()
            if root is None:
                _fail('not_found')
            lock = None
            try:
                lock = self._file_lock(root)
                items, observed = self._load(root)
                existing = next((note for note in items if note['id'] == identifier), None)
                if existing is None:
                    _fail('not_found')
                if existing['context']['datasetId'] != data.dataset_id or existing['context']['source'] != data.source:
                    _fail('stale_note')
                if existing['context']['scope'] != current['scope']:
                    _fail('wrong_scope')
                if existing['revision'] != revision:
                    _fail('revision_conflict')
                fields = _fields(payload['fields'], existing['fields'])
                updated = dict(existing, revision=revision + 1, fields=fields, updatedAt=_now(existing['updatedAt']))
                _validate_note(updated)
                self._save(root, [updated if note['id'] == identifier else note for note in items], observed)
                return self._public(updated, current)
            finally:
                if lock is not None:
                    os.close(lock)
                os.close(root)
