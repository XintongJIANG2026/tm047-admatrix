"""Bounded, independent Feishu reads; never activates application data.

Credentials are supplied by the caller. This module does not discover local
credentials, mint tokens, write cloud resources, or persist responses.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
import json
import math
import re
import socket
import time
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ORIGIN = 'https://open.feishu.cn'
_IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{1,200}')
_MESSAGES = {
    'invalid_input': '只读请求参数无效。',
    'unauthorized': '读取凭据无效或已过期。',
    'denied': '应用或资源读取权限不足。',
    'rate_limited': '读取受到限流；已达到本次重试上限。',
    'server_error': '飞书读取暂时失败；已达到本次重试上限。',
    'http_error': '飞书读取返回非成功状态。',
    'api_error': '飞书读取返回非成功业务状态。',
    'redirect': '只读接口拒绝重定向。',
    'timeout': '只读请求超时；已达到本次重试上限。',
    'network': '只读请求未能建立连接。',
    'transport': '只读传输失败。',
    'response_limit': '只读响应超过本地大小上限。',
    'invalid_json': '只读响应不是有效JSON。',
    'invalid_response': '只读响应结构无效。',
    'pagination': '文档分页不完整或出现循环。',
    'resource_limit': '读取范围或资源数量超过本地上限。',
    'range_mismatch': '响应单元格范围与明确请求不一致。',
    'unresolved_resource': '嵌入资源无法唯一对应明确的电子表格与工作表。',
    'credential_reflection': '只读响应包含读取凭据，已拒绝暂存。',
}
_WARNINGS = {
    'range_incomplete': '响应未证明完整覆盖明确请求范围。',
    'sheet_revision_missing': '单元格响应缺少可比较的工作表版本，一致性未验证。',
    'sheet_revision_changed': '两次单元格读取版本不同。',
    'document_revision_missing': '父文档缺少可比较版本，一致性未验证。',
    'document_revision_changed': '读取期间父文档版本发生变化。',
    'duplicate_candidates': '同一嵌入资源出现多个位置，保留全部位置，不自动选第一项。',
    'sheet_revision_conflict': '响应中的版本字段相互冲突，一致性未验证。',
    'sheet_metadata_changed': '读取期间工作表元数据发生变化。',
    'document_association_changed': '读取期间指定文档块的嵌入资源关联发生变化。',
    'major_dimension_missing': '响应未声明数据方向；原始结构保留，行列映射尚未独立验证。',
    'cross_resource_transaction_unverified': '版本检查不证明父文档与嵌入资源具有跨资源事务一致性。',
}


class FeishuReadError(ValueError):
    """Controlled error which never stores server bodies or credentials."""
    def __init__(self, category: str, status: int | None = None):
        self.category = category if category in _MESSAGES else 'transport'
        self.status = status if type(status) is int and 100 <= status <= 599 else None
        self.retryable = self.category in {'timeout', 'rate_limited', 'server_error'}
        super().__init__(_MESSAGES[self.category])

    def public_dict(self):
        return dict(category=self.category, status=self.status, retryable=self.retryable,
                    message=str(self))


@dataclass(frozen=True)
class ReadLimits:
    timeout_seconds: float = 10
    max_response_bytes: int = 4 * 1024 * 1024
    max_pages: int = 20
    max_blocks: int = 10000
    max_sheets: int = 200
    max_rows: int = 5000
    max_columns: int = 200
    max_cells: int = 100000
    max_requests: int = 64
    max_total_response_bytes: int = 16 * 1024 * 1024
    max_retries: int = 2
    max_retry_after_seconds: float = 5

    def __post_init__(self):
        for name, upper in [('max_response_bytes', 15 * 1024 * 1024), ('max_pages', 100),
                            ('max_blocks', 50000), ('max_sheets', 1000),
                            ('max_rows', 1000000), ('max_columns', 18278), ('max_cells', 1000000),
                            ('max_requests', 1000), ('max_total_response_bytes', 64 * 1024 * 1024)]:
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= upper:
                raise FeishuReadError('invalid_input')
        if type(self.max_retries) is not int or not 0 <= self.max_retries <= 5:
            raise FeishuReadError('invalid_input')
        for value in [self.timeout_seconds, self.max_retry_after_seconds]:
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 60:
                raise FeishuReadError('invalid_input')
        if self.timeout_seconds == 0:
            raise FeishuReadError('invalid_input')


@dataclass(frozen=True, repr=False)
class HttpResponse:
    status: int
    body: bytes
    headers: dict[str, str]

    def __repr__(self):
        size = len(self.body) if isinstance(self.body, bytes) else '?'
        status = self.status if type(self.status) is int else '?'
        return f'<FeishuHttpResponse status={status!r} bytes={size}; content redacted>'


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise FeishuReadError('redirect', code) from None


class UrllibTransport:
    """GET transport with redirects and environment proxy discovery disabled."""
    def __init__(self, *, opener=None):
        self._opener = opener if opener is not None else build_opener(ProxyHandler({}), _RejectRedirects())

    def __call__(self, request: Request, timeout: float, max_bytes: int) -> HttpResponse:
        if (type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60 or
                type(max_bytes) is not int or not 1 <= max_bytes <= 15 * 1024 * 1024):
            raise FeishuReadError('invalid_input')
        _validate_request(request)
        try:
            with self._opener.open(request, timeout=timeout) as response:
                body = response.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise FeishuReadError('response_limit')
                return HttpResponse(response.status, body, {})
        except HTTPError as exc:
            # Error content and headers are not retained, except bounded retry timing.
            retry_after = exc.headers.get('Retry-After') if exc.headers is not None else None
            exc.close()
            return HttpResponse(exc.code, b'', {'Retry-After': retry_after} if retry_after else {})
        except (TimeoutError, socket.timeout):
            raise FeishuReadError('timeout') from None
        except URLError as exc:
            category = 'timeout' if isinstance(exc.reason, (TimeoutError, socket.timeout)) else 'network'
            raise FeishuReadError(category) from None
        except FeishuReadError:
            raise
        except Exception:
            raise FeishuReadError('transport') from None


def validate_identifier(value):
    if not isinstance(value, str) or _IDENTIFIER.fullmatch(value) is None:
        raise FeishuReadError('invalid_input')
    return value


_identifier = validate_identifier


def _validate_request(request):
    """The transport cannot be used as a generic URL proxy or write client."""
    if not isinstance(request, Request):
        raise FeishuReadError('invalid_input')
    parsed = urlparse(request.full_url)
    if (request.get_method() != 'GET' or request.data is not None or parsed.scheme != 'https' or
            parsed.netloc != 'open.feishu.cn' or parsed.fragment):
        raise FeishuReadError('invalid_input')
    path = unquote(parsed.path)
    query = parse_qs(parsed.query, keep_blank_values=True)
    if any(len(value) != 1 for value in query.values()):
        raise FeishuReadError('invalid_input')
    if re.fullmatch(r'/open-apis/docx/v1/documents/[A-Za-z0-9_-]{1,200}', path):
        valid = not query
    elif re.fullmatch(r'/open-apis/docx/v1/documents/[A-Za-z0-9_-]{1,200}/blocks', path):
        valid = (set(query) <= {'document_revision_id', 'page_size', 'page_token'} and
                 query.get('document_revision_id') == ['-1'] and query.get('page_size') == ['500'])
    elif re.fullmatch(r'/open-apis/sheets/v3/spreadsheets/[A-Za-z0-9_-]{1,200}/sheets/query', path):
        valid = not query
    elif re.fullmatch(r'/open-apis/sheets/v2/spreadsheets/[A-Za-z0-9_-]{1,200}/values/[A-Za-z0-9_-]{1,200}![A-Z]+[1-9]\d*:[A-Z]+[1-9]\d*', path):
        valid = (set(query) <= {'valueRenderOption', 'dateTimeRenderOption'} and
                 query.get('valueRenderOption', [None])[0] in VALUE_RENDER_OPTIONS and
                 ('dateTimeRenderOption' not in query or query['dateTimeRenderOption'][0] in DATE_TIME_RENDER_OPTIONS))
    else:
        valid = False
    if not valid:
        raise FeishuReadError('invalid_input')


def _column_number(label):
    result = 0
    for character in label:
        result = result * 26 + ord(character) - ord('A') + 1
    return result


def _column_label(number):
    result = ''
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(ord('A') + remainder) + result
    return result


@dataclass(frozen=True)
class BoundedRange:
    start_row: int
    end_row: int
    start_column: int
    end_column: int

    @property
    def a1(self):
        return (f'{_column_label(self.start_column)}{self.start_row}:'
                f'{_column_label(self.end_column)}{self.end_row}')

    @property
    def rows(self):
        return self.end_row - self.start_row + 1

    @property
    def columns(self):
        return self.end_column - self.start_column + 1


def parse_a1_range(value: str, limits: ReadLimits | None = None) -> BoundedRange:
    limits = limits or ReadLimits()
    if not isinstance(limits, ReadLimits):
        raise FeishuReadError('invalid_input')
    if not isinstance(value, str) or len(value) > 60:
        raise FeishuReadError('invalid_input')
    match = re.fullmatch(r'([A-Za-z]{1,4})([1-9]\d{0,6})(?::([A-Za-z]{1,4})([1-9]\d{0,6}))?', value)
    if match is None:
        raise FeishuReadError('invalid_input')
    start_col, start_row, end_col, end_row = match.groups()
    result = BoundedRange(int(start_row), int(end_row or start_row),
                          _column_number(start_col.upper()), _column_number((end_col or start_col).upper()))
    if result.start_row > result.end_row or result.start_column > result.end_column:
        raise FeishuReadError('invalid_input')
    if (result.end_row > limits.max_rows or result.end_column > limits.max_columns or
            result.rows * result.columns > limits.max_cells):
        raise FeishuReadError('resource_limit')
    return result


parse_range = parse_a1_range


def _revision(value):
    if type(value) is int and value >= 0:
        return str(value)
    return None


def _sheet_revision(value):
    return str(value) if type(value) is int and value >= 0 else None


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _finite_json_tree(value):
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, float) and not math.isfinite(current):
            return False
        if isinstance(current, dict):
            pending.extend(current.values())
        elif isinstance(current, list):
            pending.extend(current)
    return True


def embedded_candidates(items):
    """Preserve every occurrence; candidate grouping is not resource selection."""
    groups = {}
    for index, block in enumerate(items):
        sheet = block.get('sheet') if isinstance(block, dict) else None
        token = sheet.get('token') if isinstance(sheet, dict) else None
        if not isinstance(token, str) or not token or len(token) > 500:
            continue
        candidate = groups.setdefault(token, dict(compositeToken=token, occurrences=[]))
        candidate['occurrences'].append(dict(blockId=block.get('block_id'), index=index))
    return [dict(candidate, duplicate=len(candidate['occurrences']) > 1) for candidate in groups.values()]


def resolve_candidate(composite_token, *, sheets=None, spreadsheet_token=None, sheet_id=None):
    """Resolve only explicit exact IDs or a unique metadata-matched suffix."""
    if not isinstance(composite_token, str) or not 0 < len(composite_token) <= 500:
        raise FeishuReadError('unresolved_resource')
    if (spreadsheet_token is None) != (sheet_id is None):
        raise FeishuReadError('unresolved_resource')
    if spreadsheet_token is not None:
        spreadsheet_token, sheet_id = _identifier(spreadsheet_token), _identifier(sheet_id)
        if composite_token != spreadsheet_token + '_' + sheet_id:
            raise FeishuReadError('unresolved_resource')
        matches = [(spreadsheet_token, sheet_id)]
    else:
        if not isinstance(sheets, list) or not sheets:
            raise FeishuReadError('unresolved_resource')
        matches = []
        for sheet in sheets:
            identifier = sheet.get('sheet_id') if isinstance(sheet, dict) else None
            if not isinstance(identifier, str) or _IDENTIFIER.fullmatch(identifier) is None:
                raise FeishuReadError('invalid_response')
            suffix = '_' + identifier
            if composite_token.endswith(suffix):
                prefix = composite_token[:-len(suffix)]
                if _IDENTIFIER.fullmatch(prefix):
                    matches.append((prefix, identifier))
        if len(matches) != 1:
            raise FeishuReadError('unresolved_resource')
    token, identifier = matches[0]
    if sheets is not None:
        if not isinstance(sheets, list) or sum(isinstance(sheet, dict) and sheet.get('sheet_id') == identifier
                                              for sheet in sheets) != 1:
            raise FeishuReadError('unresolved_resource')
    return dict(spreadsheetToken=token, sheetId=identifier)


class FeishuReadonlyClient:
    def __init__(self, token: str, *, transport=None, limits: ReadLimits | None = None,
                 sleep: Callable[[float], None] = time.sleep, now: Callable[[], float] = time.time):
        if (not isinstance(token, str) or not 0 < len(token) <= 8192 or
                any(ord(char) < 33 or ord(char) > 126 for char in token)):
            raise FeishuReadError('invalid_input')
        if limits is not None and not isinstance(limits, ReadLimits):
            raise FeishuReadError('invalid_input')
        if not callable(sleep) or not callable(now) or (transport is not None and not callable(transport)):
            raise FeishuReadError('invalid_input')
        self._token = token
        self.limits = limits or ReadLimits()
        self._transport = transport or UrllibTransport()
        self._sleep, self._now = sleep, now
        self._stats = dict(requests=0, responseBytes=0, retries=0)

    @property
    def stats(self):
        return dict(self._stats)

    def __repr__(self):
        return '<FeishuReadonlyClient origin=open.feishu.cn; credential redacted>'

    def _retry_delay(self, response, attempt):
        delay = min(.25 * (2 ** attempt), self.limits.max_retry_after_seconds)
        value = next((value for key, value in response.headers.items() if str(key).lower() == 'retry-after'), None)
        if not isinstance(value, str) or len(value) > 128:
            return delay
        try:
            if re.fullmatch(r'\d+(?:\.\d+)?', value):
                requested = float(value)
            else:
                stamp = parsedate_to_datetime(value)
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=timezone.utc)
                requested = stamp.timestamp() - self._now()
            if math.isfinite(requested):
                return min(max(requested, 0), self.limits.max_retry_after_seconds)
        except (ValueError, TypeError, OverflowError):
            pass
        return delay

    def _get(self, path, params=None):
        # Only the fixed route builders below call this method.
        url = ORIGIN + path + ('?' + urlencode(params) if params else '')
        for attempt in range(self.limits.max_retries + 1):
            request = Request(url, method='GET', headers={'Authorization': 'Bearer ' + self._token,
                                                        'Accept': 'application/json'})
            _validate_request(request)
            if self._stats['requests'] >= self.limits.max_requests:
                raise FeishuReadError('resource_limit')
            remaining_bytes = self.limits.max_total_response_bytes - self._stats['responseBytes']
            if remaining_bytes <= 0:
                raise FeishuReadError('response_limit')
            self._stats['requests'] += 1
            if attempt:
                self._stats['retries'] += 1
            try:
                response = self._transport(request, self.limits.timeout_seconds,
                                           min(self.limits.max_response_bytes, remaining_bytes))
            except FeishuReadError as error:
                if error.category == 'timeout' and attempt < self.limits.max_retries:
                    self._sleep(min(.25 * (2 ** attempt), self.limits.max_retry_after_seconds))
                    continue
                raise error from None
            except (TimeoutError, socket.timeout):
                if attempt < self.limits.max_retries:
                    self._sleep(min(.25 * (2 ** attempt), self.limits.max_retry_after_seconds))
                    continue
                raise FeishuReadError('timeout') from None
            except Exception:
                raise FeishuReadError('transport') from None
            if (not isinstance(response, HttpResponse) or type(response.status) is not int or
                    not isinstance(response.body, bytes) or not isinstance(response.headers, dict)):
                raise FeishuReadError('invalid_response')
            self._stats['responseBytes'] += len(response.body)
            if len(response.body) > min(self.limits.max_response_bytes, remaining_bytes):
                raise FeishuReadError('response_limit')
            if self._token.encode('ascii') in response.body:
                raise FeishuReadError('credential_reflection')
            if 300 <= response.status < 400:
                raise FeishuReadError('redirect', response.status)
            category = ('unauthorized' if response.status == 401 else 'denied' if response.status == 403 else
                        'rate_limited' if response.status == 429 else 'server_error' if 500 <= response.status <= 599 else
                        'http_error' if response.status != 200 else None)
            if category:
                if category in {'rate_limited', 'server_error'} and attempt < self.limits.max_retries:
                    self._sleep(self._retry_delay(response, attempt))
                    continue
                raise FeishuReadError(category, response.status)
            try:
                body = json.loads(response.body, object_pairs_hook=_unique_json_object,
                                  parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            except (ValueError, UnicodeDecodeError, RecursionError):
                raise FeishuReadError('invalid_json') from None
            if not _finite_json_tree(body):
                raise FeishuReadError('invalid_json')
            if self._contains_credential(body):
                raise FeishuReadError('credential_reflection')
            if not isinstance(body, dict) or type(body.get('code')) is not int:
                raise FeishuReadError('invalid_response')
            if body['code'] != 0:
                raise FeishuReadError('api_error', 200)
            data = body.get('data')
            if not isinstance(data, dict):
                raise FeishuReadError('invalid_response')
            return data
        raise FeishuReadError('transport')

    def _contains_credential(self, value):
        pending = [value]
        while pending:
            current = pending.pop()
            if isinstance(current, str) and self._token in current:
                return True
            if isinstance(current, dict):
                pending.extend(current.keys())
                pending.extend(current.values())
            elif isinstance(current, list):
                pending.extend(current)
        return False

    def get_document(self, document_id):
        identifier = _identifier(document_id)
        data = self._get(f'/open-apis/docx/v1/documents/{quote(identifier, safe="")}')
        document = data.get('document')
        if (not isinstance(document, dict) or
                ('document_id' in document and document['document_id'] != identifier)):
            raise FeishuReadError('invalid_response')
        return document

    def list_blocks(self, document_id):
        identifier = _identifier(document_id)
        items, seen_tokens, positions = [], set(), []
        page_token = None
        for page in range(self.limits.max_pages):
            params = dict(document_revision_id=-1, page_size=500)
            if page_token is not None:
                params['page_token'] = page_token
            data = self._get(f'/open-apis/docx/v1/documents/{quote(identifier, safe="")}/blocks', params)
            batch, has_more = data.get('items'), data.get('has_more')
            if not isinstance(batch, list) or any(not isinstance(item, dict) for item in batch) or type(has_more) is not bool:
                raise FeishuReadError('invalid_response')
            if len(batch) > 500 or len(items) + len(batch) > self.limits.max_blocks:
                raise FeishuReadError('resource_limit')
            items.extend(batch)
            positions.extend(dict(page=page + 1, index=index) for index in range(len(batch)))
            if not has_more:
                return dict(items=items, positions=positions, pages=page + 1, complete=True)
            next_token = data.get('page_token')
            if (not isinstance(next_token, str) or not 0 < len(next_token) <= 2048 or
                    next_token in seen_tokens or any(ord(char) < 32 for char in next_token)):
                raise FeishuReadError('pagination')
            seen_tokens.add(next_token)
            page_token = next_token
        raise FeishuReadError('pagination')

    def discover_document(self, document_id):
        before = self.get_document(document_id)
        blocks = self.list_blocks(document_id)
        after = self.get_document(document_id)
        first, last = _revision(before.get('revision_id')), _revision(after.get('revision_id'))
        verified = first is not None and first == last
        changed = first is not None and last is not None and first != last
        warnings = ([] if verified else ['document_revision_changed' if changed else 'document_revision_missing'])
        candidates = embedded_candidates(blocks['items'])
        if any(candidate['duplicate'] for candidate in candidates):
            warnings.append('duplicate_candidates')
        return dict(kind='document_discovery', status='staged' if verified else 'changed_during_read' if changed else 'incomplete',
                    documentBefore=before, documentAfter=after, blocks=blocks, candidates=candidates,
                    consistencyVerified=verified, warningCodes=warnings, activation=False)

    def query_sheets(self, spreadsheet_token):
        token = _identifier(spreadsheet_token)
        data = self._get(f'/open-apis/sheets/v3/spreadsheets/{quote(token, safe="")}/sheets/query')
        sheets = data.get('sheets')
        if not isinstance(sheets, list) or any(not isinstance(sheet, dict) for sheet in sheets):
            raise FeishuReadError('invalid_response')
        if len(sheets) > self.limits.max_sheets:
            raise FeishuReadError('resource_limit')
        identifiers = []
        for sheet in sheets:
            identifier = sheet.get('sheet_id')
            if not isinstance(identifier, str) or _IDENTIFIER.fullmatch(identifier) is None or identifier in identifiers:
                raise FeishuReadError('invalid_response')
            identifiers.append(identifier)
        return sheets

    def read_range(self, spreadsheet_token, sheet_id, a1_range, *, value_render_option,
                   date_time_render_option=None):
        """Read a fixed rectangle, keeping returned ragged values and nulls intact."""
        token, identifier = _identifier(spreadsheet_token), _identifier(sheet_id)
        bounds = parse_range(a1_range, self.limits)
        # These candidate enum spellings are not verified tenant semantics.
        if not isinstance(value_render_option, str) or value_render_option not in VALUE_RENDER_OPTIONS:
            raise FeishuReadError('invalid_input')
        if date_time_render_option is not None and (not isinstance(date_time_render_option, str) or
                                                     date_time_render_option not in DATE_TIME_RENDER_OPTIONS):
            raise FeishuReadError('invalid_input')
        params = dict(valueRenderOption=value_render_option)
        if date_time_render_option is not None:
            params['dateTimeRenderOption'] = date_time_render_option
        requested = identifier + '!' + bounds.a1
        data = self._get(f'/open-apis/sheets/v2/spreadsheets/{quote(token, safe="")}/values/{quote(requested, safe="")}', params)
        value_range = data.get('valueRange')
        if not isinstance(value_range, dict):
            raise FeishuReadError('invalid_response')
        major_dimension = value_range.get('majorDimension')
        if 'majorDimension' in value_range and major_dimension != 'ROWS':
            raise FeishuReadError('invalid_response')
        if 'spreadsheetToken' in data and data['spreadsheetToken'] != token:
            raise FeishuReadError('range_mismatch')
        values = value_range.get('values', [])
        if not isinstance(values, list) or any(not isinstance(row, list) for row in values):
            raise FeishuReadError('invalid_response')
        returned = value_range.get('range')
        returned_bounds = None
        if returned is not None:
            if not isinstance(returned, str) or not returned.startswith(identifier + '!'):
                raise FeishuReadError('range_mismatch')
            try:
                returned_bounds = parse_range(returned[len(identifier) + 1:], self.limits)
            except FeishuReadError:
                raise FeishuReadError('range_mismatch') from None
            if (returned_bounds.start_row != bounds.start_row or returned_bounds.start_column != bounds.start_column or
                    returned_bounds.end_row > bounds.end_row or returned_bounds.end_column > bounds.end_column):
                raise FeishuReadError('range_mismatch')
        capacity = returned_bounds or bounds
        if len(values) > capacity.rows or any(len(row) > capacity.columns for row in values):
            raise FeishuReadError('range_mismatch')
        cells = []
        for row_offset in range(bounds.rows):
            row = values[row_offset] if row_offset < len(values) else []
            for column_offset in range(bounds.columns):
                physical_row = bounds.start_row + row_offset
                physical_column = bounds.start_column + column_offset
                cell = dict(row=physical_row, column=physical_column,
                            address=f'{_column_label(physical_column)}{physical_row}',
                            returned=row_offset < len(values) and column_offset < len(row))
                if cell['returned']:
                    cell['value'] = row[column_offset]
                cells.append(cell)
        revision = _sheet_revision(value_range.get('revision'))
        top_revision = _sheet_revision(data.get('revision')) if 'revision' in data else None
        conflict = 'revision' in data and (revision is None or top_revision is None or top_revision != revision)
        return dict(requestedRange=requested, returnedRange=returned, values=values, cells=cells,
                    revision=revision, revisionConflict=conflict, rawResponse=data,
                    majorDimension=major_dimension, rowDimensionDeclared=major_dimension == 'ROWS',
                    complete=returned_bounds == bounds, bounds=bounds)

    def stage_read(self, spreadsheet_token, sheet_id, a1_range, *, document_id=None,
                   block_id=None, date_time_render_option=None):
        token, identifier = _identifier(spreadsheet_token), _identifier(sheet_id)
        bounds = parse_range(a1_range, self.limits)
        if date_time_render_option is not None and (not isinstance(date_time_render_option, str) or
                                                     date_time_render_option not in DATE_TIME_RENDER_OPTIONS):
            raise FeishuReadError('invalid_input')
        if (document_id is None) != (block_id is None):
            raise FeishuReadError('invalid_input')
        if document_id is not None:
            document_id, block_id = _identifier(document_id), _identifier(block_id)
        before = self.get_document(document_id) if document_id is not None else None
        blocks = self.list_blocks(document_id) if document_id is not None else None
        sheets = self.query_sheets(token)
        selected = [sheet for sheet in sheets if sheet['sheet_id'] == identifier]
        if len(selected) != 1:
            raise FeishuReadError('unresolved_resource')
        candidates = embedded_candidates(blocks['items']) if blocks is not None else []
        matched = [candidate for candidate in candidates if candidate['compositeToken'] == token + '_' + identifier]
        if document_id is not None and not self._association_matches(blocks['items'], block_id, token, identifier):
            raise FeishuReadError('unresolved_resource')
        self._check_grid_bounds(selected[0], bounds)
        raw = self.read_range(token, identifier, bounds.a1, value_render_option=UNFORMATTED_VALUE,
                              date_time_render_option=date_time_render_option)
        formatted = self.read_range(token, identifier, bounds.a1, value_render_option=FORMATTED_VALUE,
                                    date_time_render_option=date_time_render_option)
        sheets_after = self.query_sheets(token)
        selected_after = [sheet for sheet in sheets_after if sheet['sheet_id'] == identifier]
        metadata_verified = (len(selected_after) == 1 and
                             self._metadata_identity(selected[0]) == self._metadata_identity(selected_after[0]))
        blocks_after = self.list_blocks(document_id) if document_id is not None else None
        after = self.get_document(document_id) if document_id is not None else None
        warnings, changed = [], False
        if not raw['complete'] or not formatted['complete']:
            warnings.append('range_incomplete')
        raw_revision, formatted_revision = raw['revision'], formatted['revision']
        sheet_verified = (raw_revision is not None and raw_revision == formatted_revision and
                          not raw['revisionConflict'] and not formatted['revisionConflict'])
        if raw_revision is None or formatted_revision is None:
            warnings.append('sheet_revision_missing')
        elif raw_revision != formatted_revision:
            warnings.append('sheet_revision_changed')
            changed = True
        if raw['revisionConflict'] or formatted['revisionConflict']:
            warnings.append('sheet_revision_conflict')
        if not raw['rowDimensionDeclared'] or not formatted['rowDimensionDeclared']:
            warnings.append('major_dimension_missing')
        if not metadata_verified:
            warnings.append('sheet_metadata_changed')
            changed = True
        document_verified = document_id is None
        association_verified = document_id is None
        first = _revision(before.get('revision_id')) if before is not None else None
        last = _revision(after.get('revision_id')) if after is not None else None
        if document_id is not None:
            association_verified = self._association_matches(blocks_after['items'], block_id, token, identifier)
            if not association_verified:
                warnings.append('document_association_changed')
                changed = True
            document_verified = first is not None and first == last
            if first is None or last is None:
                warnings.append('document_revision_missing')
            elif not document_verified:
                warnings.append('document_revision_changed')
                changed = True
            warnings.append('cross_resource_transaction_unverified')
        if any(candidate['duplicate'] for candidate in matched):
            warnings.append('duplicate_candidates')
        complete = raw['complete'] and formatted['complete']
        verified = complete and sheet_verified and document_verified and metadata_verified and association_verified
        source = dict(kind='docx_embedded_sheet' if document_id is not None else 'spreadsheet',
                      spreadsheetToken=token, sheetId=identifier, requestedRange=raw['requestedRange'])
        if document_id is not None:
            source.update(documentId=document_id, blockId=block_id,
                          documentRevisionBefore=first, documentRevisionAfter=last)
        return dict(status='changed_during_read' if changed else 'staged' if verified else 'incomplete',
                    source=source,
                    read=dict(rawCalculatedValues=raw['values'], formattedValues=formatted['values'],
                              rawCells=raw['cells'], formattedCells=formatted['cells'],
                              rawRevision=raw_revision, formattedRevision=formatted_revision,
                              returnedRawRange=raw['returnedRange'], returnedFormattedRange=formatted['returnedRange'],
                              valueRenderOptions=[UNFORMATTED_VALUE, FORMATTED_VALUE],
                              dateTimeRenderOption=date_time_render_option,
                              renderSemanticsVerified=False, dateSemanticsVerified=False,
                              rawMajorDimension=raw['majorDimension'], formattedMajorDimension=formatted['majorDimension'],
                              rowDimensionDeclared=raw['rowDimensionDeclared'] and formatted['rowDimensionDeclared'],
                              coordinateSemanticsVerified=False,
                              physicalRows=list(range(bounds.start_row, bounds.end_row + 1)),
                              physicalColumns=[_column_label(column) for column in range(bounds.start_column, bounds.end_column + 1)],
                              complete=complete, consistencyVerified=verified,
                              metadataVerified=metadata_verified, associationVerified=association_verified,
                              warningCodes=warnings),
                    privateResponses=dict(documentBefore=before, documentAfter=after, blocks=blocks, sheets=sheets,
                                          blocksAfter=blocks_after, sheetsAfter=sheets_after,
                                          rawValues=raw['rawResponse'], formattedValues=formatted['rawResponse']),
                    activation=False)

    @staticmethod
    def _association_matches(items, block_id, token, sheet_id):
        blocks = [block for block in items if block.get('block_id') == block_id]
        return (len(blocks) == 1 and isinstance(blocks[0].get('sheet'), dict) and
                blocks[0]['sheet'].get('token') == token + '_' + sheet_id)

    @staticmethod
    def _metadata_identity(sheet):
        # Keep presence distinct from explicit null. Do not interpret cells/merges.
        fields = ('sheet_id', 'title', 'index', 'hidden', 'resource_type', 'grid_properties', 'merges')
        return {field: sheet[field] for field in fields if field in sheet}

    @staticmethod
    def _check_grid_bounds(sheet, bounds):
        grid = sheet.get('grid_properties')
        if not isinstance(grid, dict):
            return
        for key, end in [('row_count', bounds.end_row), ('column_count', bounds.end_column)]:
            value = grid.get(key)
            if type(value) is int and value >= 0 and end > value:
                raise FeishuReadError('resource_limit')

# Candidate query strings only. Their tenant behavior remains unverified; every
# staged result explicitly records that limit rather than inferring semantics.
UNFORMATTED_VALUE = 'UnformattedValue'
FORMATTED_VALUE = 'FormattedValue'
VALUE_RENDER_OPTIONS = frozenset({UNFORMATTED_VALUE, FORMATTED_VALUE})
DATE_TIME_RENDER_OPTIONS = frozenset({'SerialNumber', 'FormattedString'})


def public_summary(result):
    """Whitelist metadata only. The full result belongs in private caller storage."""
    if not isinstance(result, dict) or result.get('status') not in {'staged', 'incomplete', 'changed_during_read'}:
        raise FeishuReadError('invalid_input')
    if result.get('kind') == 'document_discovery':
        blocks, candidates = result.get('blocks', {}), result.get('candidates', [])
        if not isinstance(blocks, dict) or not isinstance(candidates, list):
            raise FeishuReadError('invalid_input')
        codes = [code for code in result.get('warningCodes', []) if code in _WARNINGS]
        return dict(status=result['status'], sourceKind='docx', activation=False,
                    complete=blocks.get('complete') is True,
                    consistencyVerified=result.get('consistencyVerified') is True,
                    blockCount=len(blocks.get('items', [])), pages=blocks.get('pages'),
                    candidateCount=len(candidates),
                    embeddedOccurrenceCount=sum(len(candidate.get('occurrences', [])) for candidate in candidates if isinstance(candidate, dict)),
                    warnings=[dict(code=code, message=_WARNINGS[code]) for code in codes])
    read, source = result.get('read'), result.get('source')
    if not isinstance(read, dict) or not isinstance(source, dict):
        raise FeishuReadError('invalid_input')
    kind = source.get('kind')
    if kind not in {'spreadsheet', 'docx_embedded_sheet'}:
        raise FeishuReadError('invalid_input')
    codes = [code for code in read.get('warningCodes', []) if code in _WARNINGS]
    return dict(status=result['status'], sourceKind=kind, activation=False,
                complete=read.get('complete') is True, consistencyVerified=read.get('consistencyVerified') is True,
                requestedRows=len(read.get('physicalRows', [])), requestedColumns=len(read.get('physicalColumns', [])),
                rawReturnedCells=sum(cell.get('returned') is True for cell in read.get('rawCells', []) if isinstance(cell, dict)),
                formattedReturnedCells=sum(cell.get('returned') is True for cell in read.get('formattedCells', []) if isinstance(cell, dict)),
                rawRevisionPresent=read.get('rawRevision') is not None,
                formattedRevisionPresent=read.get('formattedRevision') is not None,
                renderSemanticsVerified=False, dateSemanticsVerified=False,
                warnings=[dict(code=code, message=_WARNINGS[code]) for code in codes])
