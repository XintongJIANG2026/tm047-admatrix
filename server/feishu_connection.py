"""Explicit official Feishu GET -> private preview -> human-confirmed activation.

Cloud requests use the bounded existing client. Credentials and raw reads stay
outside the distributable project. No cloud writes, OAuth or message APIs.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import threading
import uuid
from urllib.parse import urlsplit

from core import DataError
from feishu_readonly import FeishuReadError, FeishuReadonlyClient, ReadLimits, parse_a1_range, validate_identifier
from feishu_staging import FeishuStagingStore, StagingError
from period_data import HEADER, PeriodDataset

FIELDS = {'title', 'url', 'year', 'onlyPeriod', 'documentId', 'blockId',
          'spreadsheetToken', 'sheetId', 'range', 'tokenKind'}


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class PrivateJson:
    """Use the staging store's no-follow, owned-directory checks for configuration."""
    def __init__(self, directory):
        self.guard = FeishuStagingStore(Path(directory))

    def read(self, name):
        root = descriptor = None
        try:
            try:
                root = self.guard._open_root()
            except StagingError as error:
                if error.category == 'not_found': return None
                raise
            try:
                descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=root)
            except FileNotFoundError:
                return None
            observed = os.fstat(descriptor)
            if (not stat.S_ISREG(observed.st_mode) or observed.st_nlink != 1 or
                    stat.S_IMODE(observed.st_mode) != 0o600 or observed.st_uid != os.getuid() or
                    observed.st_size > 32768):
                raise DataError('飞书私有配置须为当前用户独占、权限 600 的普通文件。')
            with os.fdopen(descriptor, 'rb') as stream:
                descriptor = None
                return json.loads(stream.read(32769))
        except (OSError, ValueError, StagingError):
            raise DataError('飞书私有配置不可用；未读取其他账号或浏览器凭据。') from None
        finally:
            if descriptor is not None: os.close(descriptor)
            if root is not None: os.close(root)

    def write(self, name, payload):
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        if len(encoded) > 32768: raise DataError('飞书配置过大。')
        root = None
        temporary = '.connection-' + str(uuid.uuid4())
        try:
            root = self.guard._open_root(create=True)
            # Refuse unsafe existing files rather than silently replacing them.
            try:
                observed = os.stat(name, dir_fd=root, follow_symlinks=False)
                if not stat.S_ISREG(observed.st_mode) or observed.st_nlink != 1:
                    raise DataError('飞书配置路径不安全。')
            except FileNotFoundError:
                pass
            self.guard._write_file(root, temporary, encoded)
            os.replace(temporary, name, src_dir_fd=root, dst_dir_fd=root)
            os.fsync(root)
        except (OSError, StagingError):
            raise DataError('无法保存飞书私有配置；当前底稿保持不变。') from None
        finally:
            if root is not None:
                try: os.unlink(temporary, dir_fd=root)
                except FileNotFoundError: pass
                os.close(root)


def validate_config(value):
    if not isinstance(value, dict) or set(value) != FIELDS:
        raise DataError('请完整填写飞书读取配置。')
    result = dict(value)
    for field in ['title', 'url', 'onlyPeriod']:
        text = result[field]
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= (2000 if field == 'url' else 300) or any(ord(c) < 32 for c in text):
            raise DataError('来源名称、原表链接和核对周期须完整填写。')
        result[field] = text.strip()
    try:
        url = urlsplit(result['url'])
        valid_url = (url.scheme == 'https' and not url.username and not url.password and url.port in (None, 443) and
                     (url.hostname == 'feishu.cn' or (url.hostname or '').endswith('.feishu.cn')))
    except ValueError:
        valid_url = False
    if not valid_url:
        raise DataError('原表链接须为 HTTPS 飞书资源链接。')
    if type(result['year']) is not int or not 2000 <= result['year'] <= 2100:
        raise DataError('请填写四位报表年份。')
    if result['tokenKind'] not in ('tenant', 'user'):
        raise DataError('请选择应用或用户读取身份。')
    for field in ['documentId', 'blockId', 'spreadsheetToken', 'sheetId']:
        if not isinstance(result[field], str): raise DataError('飞书资源标识格式无效。')
        result[field] = result[field].strip()
        if result[field]: validate_identifier(result[field])
    if bool(result['documentId']) != bool(result['blockId']):
        raise DataError('嵌入表读取需要同时填写父文档和对应块；独立表可同时留空。')
    if not result['spreadsheetToken'] or not result['sheetId']:
        raise DataError('请填写明确的电子表格和工作表标识。')
    bounds = parse_a1_range(result['range'])
    result['range'] = bounds.a1
    if bounds.end_column - bounds.start_column + 1 != len(HEADER):
        raise DataError('当前周报读取应包含完整的 19 列，从“月份”到最后一个“环比”。')
    return result


class FeishuConnection:
    def __init__(self, directory, *, client_factory=FeishuReadonlyClient):
        self.private = PrivateJson(directory)
        self.stages = FeishuStagingStore(Path(directory) / 'feishu_connection_reads')
        self.client_factory = client_factory
        self.gate = threading.Lock()

    def _config(self):
        value = self.private.read('feishu_connection.json')
        if value is None: return None
        if not isinstance(value, dict) or set(value) != {'settings', 'accessToken', 'revision'}:
            raise DataError('飞书配置格式无效。')
        validate_config(value['settings'])
        token = value['accessToken']
        if not isinstance(token, str) or not 20 <= len(token) <= 8192 or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise DataError('飞书读取凭据格式无效。')
        if not isinstance(value['revision'], str) or not re.fullmatch(r'[a-f0-9-]{36}', value['revision']):
            raise DataError('飞书配置版本无效。')
        return value

    def status(self):
        try:
            config = self._config()
            receipt = self.private.read('feishu_last_read.json')
        except (ValueError, TypeError):
            return dict(configured=False, state='config_error', tokenConfigured=False, settings=None, lastRead=None)
        current = receipt if config and receipt and receipt.get('revision') == config['revision'] else None
        return dict(configured=bool(config), tokenConfigured=bool(config),
                    state='read_verified' if current and current.get('verified') else 'configured' if config else 'unconfigured',
                    settings=config['settings'] if config else None, lastRead=current)

    def configure(self, payload):
        if not isinstance(payload, dict) or set(payload) != {'settings', 'accessToken'}:
            raise DataError('飞书配置字段无效。')
        settings = validate_config(payload['settings'])
        previous = self._config()
        token = payload['accessToken']
        if token == '' and previous: token = previous['accessToken']
        if not isinstance(token, str) or not 20 <= len(token) <= 8192 or any(ord(c) < 33 or ord(c) > 126 for c in token):
            raise DataError('请在本机输入已获准的飞书读取 Token。火山模型 Key 不能用于飞书取数。')
        if token.startswith(('ark-', 'sk-')):
            raise DataError('这是模型 Key 格式，请改用飞书获准的应用或用户读取 Token。')
        if token in json.dumps(settings, ensure_ascii=False):
            raise DataError('读取凭据只能填写在专用密码输入框中。')
        with self.gate:
            self.private.write('feishu_connection.json', dict(settings=settings, accessToken=token, revision=str(uuid.uuid4())))
        return self.status()

    def read(self, base_context):
        if not self.gate.acquire(blocking=False): raise DataError('已有飞书读取正在处理，请稍后再试。')
        config = None
        try:
            config = self._config()
            if config is None: raise DataError('尚未配置飞书读取授权。当前工作底稿保持不变。')
            settings = config['settings']
            client = self.client_factory(config['accessToken'], limits=ReadLimits(timeout_seconds=10, max_retries=1))
            result = client.stage_read(settings['spreadsheetToken'], settings['sheetId'], settings['range'],
                                       document_id=settings['documentId'] or None, block_id=settings['blockId'] or None)
            fetched = utc()
            payload = dict(kind='weekly_connection_preview', configRevision=config['revision'],
                           baseContext=base_context, settings=settings, fetchedAt=fetched, upstream=result)
            manifest = self.stages.save(payload, secrets=(config['accessToken'],))
            verified = result.get('read', {}).get('complete') is True and result.get('read', {}).get('consistencyVerified') is True
            self.private.write('feishu_last_read.json', dict(revision=config['revision'], readAt=fetched, verified=verified,
                               requestCount=client.stats.get('requests'), runId=manifest['runId']))
            return self.preview(manifest['runId'], base_context)
        except (FeishuReadError, StagingError) as error:
            if config:
                try:
                    self.private.write('feishu_last_read.json', dict(revision=config['revision'], readAt=utc(),
                                       verified=False, errorCategory=error.category))
                except DataError:
                    pass
            raise
        finally:
            self.gate.release()

    def _load(self, run_id, base_context):
        payload = self.stages.load(run_id)
        config = self._config()
        if (not config or payload.get('kind') != 'weekly_connection_preview' or
                payload.get('configRevision') != config['revision'] or payload.get('baseContext') != base_context):
            raise DataError('读取配置或工作底稿已变化，请重新读取并预览。')
        fetched = datetime.fromisoformat(payload['fetchedAt'])
        if (datetime.now(timezone.utc) - fetched).total_seconds() > 900:
            raise DataError('读取预览已超过 15 分钟，请重新读取。')
        return payload

    def candidate(self, run_id, base_context):
        payload = self._load(run_id, base_context)
        read = payload['upstream'].get('read', {})
        if not (read.get('complete') is True and read.get('consistencyVerified') is True and read.get('rowDimensionDeclared') is True):
            raise DataError('本次读取的完整性、版本或行列方向未确认；当前底稿保持不变。')
        rows = read.get('formattedValues')
        if not isinstance(rows, list) or not rows or [str(v).strip() for v in rows[0]] != HEADER:
            raise DataError('读取范围的首行不是当前周报的完整表头，请核对范围后重读。')
        cooked = []
        for row in rows:
            if not isinstance(row, list) or len(row) > len(HEADER): raise DataError('周报读取的列位置不完整。')
            values = []
            for cell in row:
                if cell is None: values.append('')
                elif type(cell) in (str, int, float) and not (isinstance(cell, float) and not math.isfinite(cell)):
                    values.append(str(cell))
                else: raise DataError('源表含富文本或复杂单元格，请先核对列结构。')
            cooked.append(values)
        stream = io.StringIO(newline='')
        csv.writer(stream, delimiter='\t', lineterminator='\n').writerows(cooked)
        raw = stream.getvalue().encode('utf-8-sig')
        settings = payload['settings']
        bounds = parse_a1_range(settings['range'])
        metadata = dict(filename='飞书API周报.tsv', title=settings['title'], url=settings['url'],
                        captured_at=payload['fetchedAt'], year=settings['year'], only_period=settings['onlyPeriod'],
                        api_source=dict(spreadsheetToken=settings['spreadsheetToken'], sheetId=settings['sheetId'],
                                        range=settings['range'], startRow=bounds.start_row,
                                        revision=read.get('formattedRevision'), runId=run_id))
        data = PeriodDataset.from_tsv(raw, **metadata)
        return raw, metadata, data

    def preview(self, run_id, base_context):
        payload = self._load(run_id, base_context)
        try:
            _, _, data = self.candidate(run_id, base_context)
            summary, blocker = data.summary(), None
        except DataError as error:
            summary, blocker = None, str(error)
        read = payload['upstream'].get('read', {})
        return dict(runId=run_id, fetchedAt=payload['fetchedAt'], canActivate=summary is not None,
                    summary=summary, blocker=blocker, range=payload['settings']['range'],
                    rowCount=len(read.get('formattedValues') or []),
                    sourceRevision=read.get('formattedRevision'),
                    complete=read.get('complete') is True, consistencyVerified=read.get('consistencyVerified') is True,
                    warningCodes=read.get('warningCodes', []), activation=False)
