"""Explicit, read-only Feishu staging. Never imports or activates app state.

No arguments means a local plan. Credentials are accepted only from one named
environment variable during an explicit discover/stage operation.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import Mapping

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / 'server'))

from feishu_readonly import (FeishuReadError, FeishuReadonlyClient, ReadLimits,
                             parse_a1_range, public_summary, validate_identifier)
from feishu_staging import FeishuStagingStore, StagingError

TOKEN_ENV = 'ADMATRIX_FEISHU_ACCESS_TOKEN'
_ENV_NAME = re.compile(r'[A-Z][A-Z0-9_]{0,127}')
_PUBLIC_READ_ERRORS = {
    'invalid_input', 'unauthorized', 'denied', 'rate_limited', 'server_error',
    'http_error', 'api_error', 'redirect', 'timeout', 'network', 'transport',
    'response_limit', 'invalid_json', 'invalid_response', 'pagination',
    'resource_limit', 'range_mismatch', 'unresolved_resource',
    'request_limit', 'response_budget', 'credential_reflection',
}
_PUBLIC_STAGING_ERRORS = {
    'invalid_directory', 'forbidden_directory', 'unsafe_path', 'ownership_mismatch',
    'insecure_permissions', 'invalid_payload', 'invalid_secrets', 'size_limit',
    'credential_reflection', 'stage_exists', 'invalid_run_id', 'not_found',
    'corrupt_stage', 'storage_failure',
}


class CliError(ValueError):
    def __init__(self, category: str):
        self.category = category
        super().__init__(category)


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's usual error text echoes invalid arguments and their values.
        raise CliError('invalid_arguments') from None


def parser() -> argparse.ArgumentParser:
    result = QuietParser(description='飞书明确范围只读暂存；默认不联网，不激活数据。')
    commands = result.add_subparsers(dest='command', parser_class=QuietParser)
    plan = commands.add_parser('plan', help='只检查读取配置，不读取环境凭据或文件')
    plan.add_argument('--operation', choices=('discover', 'stage'), default='stage')
    discover = commands.add_parser('discover', help='只读发现文档嵌入资源并私有暂存')
    stage = commands.add_parser('stage', help='读取明确工作表范围并私有暂存')
    for command in (plan, discover, stage):
        command.add_argument('--document-id')
    for command in (plan, stage):
        command.add_argument('--block-id')
        command.add_argument('--spreadsheet-token')
        command.add_argument('--sheet-id')
        command.add_argument('--range', dest='a1_range')
        command.add_argument('--date-time-render-option',
                             choices=('SerialNumber', 'FormattedString'))
    for command in (discover, stage):
        command.add_argument('--token-kind', choices=('user', 'tenant'), required=True)
        command.add_argument('--token-env', default=TOKEN_ENV)
        command.add_argument('--staging-dir', type=Path)
    return result


def _validate_config(args, *, require: bool) -> list[str]:
    operation = args.operation if args.command == 'plan' else args.command
    missing = []
    fields = ('document_id',) if operation == 'discover' else (
        'spreadsheet_token', 'sheet_id', 'a1_range')
    for field in fields:
        if not getattr(args, field, None):
            missing.append(field)
    for field in ('document_id', 'block_id', 'spreadsheet_token', 'sheet_id'):
        value = getattr(args, field, None)
        if value is not None:
            validate_identifier(value)
    if getattr(args, 'a1_range', None) is not None:
        parse_a1_range(args.a1_range)
    if operation == 'stage':
        # Association is optional for standalone Sheets, but never half supplied.
        document = getattr(args, 'document_id', None)
        block = getattr(args, 'block_id', None)
        if bool(document) != bool(block):
            raise CliError('incomplete_document_association')
    if require and missing:
        raise CliError('missing_resource_config')
    return missing


def _default_state_dir(environ: Mapping[str, str]) -> Path:
    override = environ.get('ADMATRIX_PRIVATE_DIR')
    if override:
        return Path(override)
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'AdMatrix' / 'private'
    return Path.home() / '.local' / 'share' / 'admatrix' / 'private'


def _snapshot_fingerprint(directory: Path) -> tuple[str, str | None]:
    """In-memory guard only; hashes and file contents never enter receipts."""
    path = directory / 'active_snapshot.json'
    try:
        if not path.is_absolute():
            raise CliError('snapshot_check_failed')
        for ancestor in (path, *path.parents):
            if ancestor.is_symlink():
                raise CliError('snapshot_check_failed')
        if not path.exists():
            return ('absent', None)
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, 'rb') as handle:
            metadata = os.fstat(handle.fileno())
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 32 * 1024 * 1024
                    or (hasattr(os, 'getuid') and metadata.st_uid != os.getuid())):
                raise CliError('snapshot_check_failed')
            digest = hashlib.sha256()
            size = 0
            while chunk := handle.read(65536):
                size += len(chunk)
                if size > 32 * 1024 * 1024:
                    raise CliError('snapshot_check_failed')
                digest.update(chunk)
        return ('present', digest.hexdigest())
    except OSError:
        raise CliError('snapshot_check_failed') from None


def _stats(client) -> dict:
    candidate = getattr(client, 'stats', {})
    return {key: candidate[key] for key in ('requests', 'responseBytes', 'retries')
            if isinstance(candidate, dict) and type(candidate.get(key)) is int
            and candidate[key] >= 0}


def _stage_summary(result: dict) -> dict:
    # Select known fields even though the client also provides a public helper.
    summary = public_summary(result)
    allowed = {'status', 'sourceKind', 'complete', 'consistencyVerified',
               'requestedRows', 'requestedColumns', 'rawReturnedCells',
               'formattedReturnedCells', 'rawRevisionPresent', 'formattedRevisionPresent',
               'warnings', 'renderSemanticsVerified', 'dateSemanticsVerified',
               'coordinateSemanticsVerified'}
    return {key: value for key, value in summary.items() if key in allowed}


def _discovery_summary(result: dict) -> dict:
    candidate = public_summary(result)
    allowed = {'status', 'sourceKind', 'complete', 'consistencyVerified', 'blockCount',
               'pages', 'candidateCount', 'embeddedOccurrenceCount', 'warnings'}
    return {**{key: value for key, value in candidate.items() if key in allowed},
            'selectionRequired': True, 'resourceAssociationVerified': False}


def _emit(payload: dict, output) -> None:
    output.write(json.dumps(payload, ensure_ascii=False, allow_nan=False) + '\n')


def main(argv=None, *, environ=None, client_factory=FeishuReadonlyClient,
         store_factory=FeishuStagingStore, state_dir: Path | None = None,
         output=None) -> int:
    output = output if output is not None else sys.stdout
    client = None
    before = None
    active_dir = None
    command = None
    try:
        args = parser().parse_args((sys.argv[1:] if argv is None else argv) or ['plan'])
        command = args.command
        missing = _validate_config(args, require=command != 'plan')
        if command == 'plan':
            _emit({'status': 'plan', 'operation': args.operation,
                   'configurationComplete': not missing, 'missingConfig': missing,
                   'networkRequested': False, 'credentialsRead': False,
                   'privateFilesRead': False, 'privateFilesWritten': False,
                   'activation': False, 'formalConnectionVerified': False,
                   'limits': {'maxRequests': 64, 'maxTotalResponseBytes': 16777216,
                              'maxCells': 100000},
                   'nextStep': '由获批应用提供短期只读Token与核验后的资源标识；勿在聊天中粘贴Token。'},
                  output)
            return 0
        if not _ENV_NAME.fullmatch(args.token_env):
            raise CliError('invalid_token_env_name')
        selected_env = os.environ if environ is None else environ
        token = selected_env.get(args.token_env)
        if not isinstance(token, str) or not token or token.strip() != token:
            raise CliError('missing_or_invalid_token')
        # No scans, OAuth, app creation, credential refresh or browser access.
        client = client_factory(token, limits=ReadLimits())
        active_dir = state_dir if state_dir is not None else _default_state_dir(selected_env)
        before = _snapshot_fingerprint(active_dir)
        staging_dir = args.staging_dir if args.staging_dir is not None else active_dir / 'feishu_staging'
        # Constructor validates configuration without creating the directory.
        # Reject a forbidden destination before fetching any business response.
        store = store_factory(staging_dir, forbidden_roots=(PROJECT_ROOT,))
        if command == 'discover':
            result = client.discover_document(args.document_id)
            summary = _discovery_summary(result)
        else:
            result = client.stage_read(args.spreadsheet_token, args.sheet_id, args.a1_range,
                                       document_id=args.document_id, block_id=args.block_id,
                                       date_time_render_option=args.date_time_render_option)
            summary = _stage_summary(result)
        if _snapshot_fingerprint(active_dir) != before:
            raise CliError('active_snapshot_changed')
        payload = {'schemaVersion': 1, 'operation': command,
                   'declaredTokenKind': args.token_kind, 'activation': False,
                   'result': result}
        manifest = store.save(payload, secrets=(token,))
        unchanged = _snapshot_fingerprint(active_dir) == before
        _emit({'status': 'staged_for_review' if unchanged else 'active_snapshot_changed',
               'operation': command, 'runId': manifest['runId'], 'bytes': manifest['bytes'],
               'read': summary, 'stats': _stats(client),
               'activeSnapshotUnchanged': unchanged, 'activation': False,
               'formalConnectionVerified': False,
               'businessDataReconciled': False,
               'scope': '仅本次明确资源读取的私有暂存；尚未成为经营数据集。'}, output)
        return 0 if unchanged else 1
    except (CliError, FeishuReadError, StagingError, KeyboardInterrupt) as exc:
        if isinstance(exc, CliError):
            category = exc.category
        elif isinstance(exc, FeishuReadError):
            category = exc.category if exc.category in _PUBLIC_READ_ERRORS else 'read_failed'
        elif isinstance(exc, StagingError):
            category = 'staging_failed'
        else:
            category = 'interrupted'
        receipt = {'status': 'failed', 'category': category,
                   'activation': False, 'formalConnectionVerified': False,
                   'stats': _stats(client)}
        if isinstance(exc, FeishuReadError) and type(exc.status) is int:
            receipt['httpStatus'] = exc.status
        if isinstance(exc, StagingError) and exc.category in _PUBLIC_STAGING_ERRORS:
            receipt['stagingCategory'] = exc.category
        if before is not None:
            try:
                receipt['activeSnapshotUnchanged'] = _snapshot_fingerprint(active_dir) == before
            except CliError:
                receipt['activeSnapshotUnchanged'] = None
        _emit(receipt, output)
        return 2
    except Exception:
        # A dependency must not cause a traceback containing credential objects,
        # business responses, input IDs or private paths in public output.
        receipt = {'status': 'failed', 'category': 'operation_failed',
                   'activation': False, 'formalConnectionVerified': False}
        if before is not None:
            try:
                receipt['activeSnapshotUnchanged'] = _snapshot_fingerprint(active_dir) == before
            except CliError:
                receipt['activeSnapshotUnchanged'] = None
        _emit(receipt, output)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
