"""Single-user localhost server, deliberately no cloud telemetry."""
from __future__ import annotations

import json
import hashlib
import mimetypes
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from core import DataError, Dataset, parse_upload, to_csv
from local_state import LocalState
from period_data import PeriodDataset
from decision_tools import knowledge_graph, budget_draft
from budget_scenarios import compare_budget_scenarios
from ark_model import ArkPlanner
from diagnostics import diagnostics
from snapshot_review import review_snapshot
from review_notes import ReviewNotesError, ReviewNotesStore
from material_batches import parse_attachment, template_csv
from feishu_connection import FeishuConnection
from feishu_readonly import FeishuReadError
from feishu_staging import StagingError

ROOT = Path(__file__).resolve().parents[1]
LOCK = threading.RLock()
STATE_DIR = Path(os.environ.get('ADMATRIX_PRIVATE_DIR') or (
    Path.home() / 'Library' / 'Application Support' / 'AdMatrix' / 'private'
    if sys.platform == 'darwin' else Path.home() / '.local' / 'share' / 'admatrix' / 'private'))
STATE = LocalState(STATE_DIR)
MODEL = ArkPlanner(STATE_DIR)
FEISHU = FeishuConnection(STATE_DIR)
REVIEW_NOTES = ReviewNotesStore(STATE_DIR, forbidden_roots=[ROOT])
saved_snapshot = STATE.load_snapshot()
DATA = PeriodDataset.from_tsv(saved_snapshot[0], **saved_snapshot[1]) if saved_snapshot else Dataset()
MATERIALS = None
MATERIAL_PREVIEWS = {}
ALLOWED_HOSTS = {'localhost', '127.0.0.1', '[::1]'}
CONNECTORS = [
    dict(id='file', name='Excel / CSV', status='ready', description='本地读取，中文字段自动映射；首个工作表，15 MB / 100,000 行。', docs='/api/template.csv'),
    dict(id='feishu', name='飞书多维表', status='pending', description='赛事指引确认支持抖店数据集成；具体表、字段与应用读取权限尚未确认。', docs='https://open.feishu.cn/document/server-docs/docs/bitable-v1/app-table-record/list'),
    dict(id='ocean', name='巨量千川 / 巨量引擎', status='pending', description='官方 Marketing API 可用；需应用资质和广告主 OAuth 授权，当前未连接。', docs='https://open.oceanengine.com/'),
    dict(id='red', name='小红书聚光', status='pending', description='需商业开放平台应用及广告主授权，当前未连接。', docs='https://ad.xiaohongshu.com/open'),
    dict(id='tencent', name='腾讯广告', status='pending', description='需开发者应用和广告账户授权，当前未连接。', docs='https://developers.e.qq.com/'),
    dict(id='ali', name='阿里妈妈', status='pending', description='各产品接口分开申请；不能用 UniDesk 权限代替万相台权限。', docs='https://open.alimama.com/'),
]


def material_context_id(data):
    identity = [data.dataset_id, data.source, data.filename]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()[:24]


def prune_material_previews():
    now = time.monotonic()
    for token, value in list(MATERIAL_PREVIEWS.items()):
        if now - value['created'] > 600:
            del MATERIAL_PREVIEWS[token]


def material_view(data, attachment, filters=None):
    context = material_context_id(data)
    current = attachment[1] if attachment is not None and attachment[0] == context else None
    result = current.view(filters or {}) if current is not None else dict(
        schemaVersion=1, datasetId=data.dataset_id, attachmentId=None, filename=None, rows=[],
        counts=dict(totalRows=0, attachmentRows=0, identityCompleteRows=0, identityIncompleteRows=0,
                    conflictRows=0, coverageIncompleteRows=0, costUnknownRows=0, eligibleRows=0),
        totals=dict(knownCostSubtotal=None, eligibleRows=0, totalRows=0),
        notices=['尚未导入素材附件。工具级周报不能直接拆成素材和追投批次。'])
    return dict(result, available=current is not None, storage='process_memory',
                contextId=context, mainSource=data.source, mainFilename=data.filename)


def review_json(body):
    """Notes contain strings and integer revisions, never JSON floats."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError()
            result[key] = value
        return result
    def invalid(_): raise ValueError()
    try:
        result = json.loads(body, object_pairs_hook=pairs, parse_float=invalid, parse_constant=invalid)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise DataError('核对记录请求 JSON 无效。') from None
    if not isinstance(result, dict): raise DataError('请求内容必须是 JSON 对象。')
    return result


class Handler(BaseHTTPRequestHandler):
    server_version = 'AdMatrixLocal/0.1'
    review_mode = False

    def log_message(self, fmt, *args):
        # Never log bodies, filenames, questions, tokens or imported records.
        pass

    def send(self, body, code=200, kind='application/json; charset=utf-8', filename=None):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
        if filename: self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def safe_request(self):
        host = self.headers.get('Host', '').rsplit(':', 1)[0]
        if host not in ALLOWED_HOSTS:
            self.send({'error': '仅允许 localhost 访问。'}, 403)
            return False
        origin = self.headers.get('Origin')
        if origin and urlparse(origin).hostname not in ['localhost', '127.0.0.1', '::1']:
            self.send({'error': '不允许外部网页访问本地数据。'}, 403)
            return False
        return True

    def view_filters(self, query):
        allowed = {'start', 'end', 'channel', 'product'}
        unknown = set(query) - allowed - {'budget', 'objective', 'maxChange'}
        if unknown or any(len(v) != 1 for v in query.values()):
            raise DataError('筛选参数未知或重复。')
        return {k: v[0] for k, v in query.items() if k in allowed}

    def review_error(self, exc):
        category = exc.category
        code = 409 if category in {'revision_conflict', 'idempotency_conflict'} else 503 if category in {
            'platform_unavailable', 'locking_unavailable'} else 500 if category in {
            'storage_failure', 'corrupt_store', 'unsafe_path', 'ownership_mismatch', 'insecure_permissions',
            'invalid_directory', 'forbidden_directory'} else 400
        return self.send({'error': str(exc), 'category': category}, code)

    def do_GET(self):
        if not self.safe_request(): return
        url = urlparse(self.path)
        path = url.path
        try:
            with LOCK:
                root_data = DATA
                captured = STATE.load_snapshot() if path == '/api/source-audit' and root_data.source == 'feishu_snapshot' else None
            data = root_data
            query = parse_qs(url.query, keep_blank_values=True)
            if path in ['/api/knowledge-graph', '/api/diagnostics', '/api/source-audit'] and set(query) - {'start', 'end', 'channel', 'product'}:
                raise DataError('只读复盘接口只接受当前数据范围筛选。')
            if path in ['/api/summary', '/api/export.csv', '/api/plan.csv', '/api/knowledge-graph', '/api/diagnostics', '/api/source-audit']:
                data = data.filtered(self.view_filters(query))
            if path == '/api/health': return self.send({'status': 'ok', 'version': '0.1.0', 'localOnly': True})
            if path == '/api/research-lab':
                if query: raise DataError('验证台使用独立合成实验，不接受业务筛选。')
                result_path = (ROOT / 'release-evidence/research.json' if (ROOT / 'release-evidence/research.json').exists() else ROOT / 'experiments/research_lab_20261103/results.json')
                if not result_path.exists(): return self.send({'error':'尚未运行独立验证实验。'},503)
                result = json.loads(result_path.read_text())
                if result.get('source') != 'synthetic_only' or result.get('businessDataUsed') is not False:
                    return self.send({'error':'验证实验来源标记无效。'},503)
                model_path = (ROOT / 'release-evidence/models.json' if (ROOT / 'release-evidence/models.json').exists() else ROOT / 'docs/internal_reviews/ark_model_comparison_v2_20261103.json')
                comparisons = json.loads(model_path.read_text()) if model_path.exists() else {'models':[]}
                result['modelTrials'] = [dict(model=m['model'], tasks=len(m['cases']),
                    passed=sum(bool(c['passed']) for c in m['cases']),
                    httpResponses=sum(c.get('httpStatus')==200 for c in m['cases']),
                    medianLatencyMs=(sorted(c['latencyMs'] for c in m['cases'])[(len(m['cases'])-1)//2] + sorted(c['latencyMs'] for c in m['cases'])[len(m['cases'])//2])/2,
                    reportedTokens=m['usage']['reportedTokens'], unknownUsageRequests=m['usage']['unreportedRequests'])
                    for m in comparisons['models']]
                result['modelTrialProtocol'] = 'exploratory_retest_four_synthetic_tasks_not_general_benchmark'
                result['liveModel'] = MODEL.status()
                result['businessAPIConnected'] = False
                evolution_path = (ROOT / 'release-evidence/evolution/results.json' if (ROOT / 'release-evidence/evolution/results.json').exists() else ROOT / 'experiments/evolution_v2_20261104/run_01/results.json')
                if evolution_path.exists():
                    evolution = json.loads(evolution_path.read_text())
                    if evolution.get('source') == 'synthetic_only' and evolution.get('businessDataUsed') is False:
                        ablation_path = evolution_path.parent / 'ablations.json'
                        evolution['ablations'] = json.loads(ablation_path.read_text()) if ablation_path.exists() else None
                        result['evolutionV2'] = evolution
                return self.send(result)
            if path == '/api/material-batches/template.csv':
                if query: raise DataError('素材模板不接受筛选参数。')
                return self.send(template_csv(), kind='text/csv; charset=utf-8', filename='AdMatrix-material-template.csv')
            if path == '/api/material-batches':
                if set(query) - {'start', 'end', 'channel', 'product'}:
                    raise DataError('素材附表只接受期间、工具和商品筛选。')
                filters = self.view_filters(query)
                root_data.filtered(filters)
                with LOCK:
                    if DATA is not root_data: raise DataError('主数据已变化，请刷新后再读取素材附件。')
                    attachment = MATERIALS
                return self.send(material_view(root_data, attachment, filters))
            if path == '/api/review-notes':
                if set(query) - {'start', 'end', 'channel', 'product', 'includeOther'}:
                    raise DataError('核对记录范围参数未知。')
                include = query.get('includeOther', ['0'])
                if len(include) != 1 or include[0] not in {'0', '1'}:
                    raise DataError('核对记录范围参数无效。')
                filters = self.view_filters({k: v for k, v in query.items() if k != 'includeOther'})
                return self.send(REVIEW_NOTES.list(root_data, filters, include_other=include[0] == '1'))
            if path == '/api/summary': return self.send(data.summary())
            if path == '/api/knowledge-graph': return self.send(knowledge_graph(data))
            if path == '/api/diagnostics': return self.send(diagnostics(data))
            if path == '/api/source-audit':
                if root_data.source != 'feishu_snapshot':
                    return self.send(dict(available=False, datasetId=root_data.dataset_id,
                        reason='当前数据来自演示或普通文件导入，没有与之对应的周报原始采集选区。'))
                if captured is None:
                    raise DataError('当前周报的原始采集选区不可用；不会使用其他版本或私有备份。')
                result = review_snapshot(captured[0], root_data, scope_rows=data.rows, scope=data.scope)
                return self.send(dict(available=True, **result))
            if path == '/api/connectors':
                items = [dict(item) for item in CONNECTORS]
                api_snapshot = data.source == 'feishu_snapshot' and data.provenance.get('kind') == 'official_feishu_api_snapshot'
                items.insert(1, dict(id='feishu_sheet_snapshot', name='飞书周报快照',
                    status='snapshot' if data.source == 'feishu_snapshot' else 'pending',
                    description='由飞书官方只读 API 读取并经人工确认启用的周报快照。' if api_snapshot else '人工提供的周报本地只读快照；API 连接状态单独列示。',
                    docs='https://open.feishu.cn/document/ukTMukTMukTM/ugTMzUjL4EzM14COxMTN'))
                connection = FEISHU.status()
                items.insert(2, dict(id='feishu_sheets_api', name='飞书电子表格 API',
                    status='ready' if connection['state'] == 'read_verified' else 'pending',
                    description='官方只读读取已核验，可在来源页刷新并预览。' if connection['state'] == 'read_verified' else '可在来源页配置获准的读取身份，先预览再启用工作底稿。'))
                if self.review_mode:
                    items = [dict(id='review-snapshot', name='合成周报与素材', status='ready',
                                  description='评审演示使用固定样本，可以回查来源并比较预算。')]
                return self.send(dict(items=items, llm=MODEL.status(), feishu=connection, reviewMode=self.review_mode))
            if path == '/api/feishu/connection':
                if query: raise DataError('连接状态不接受查询参数。')
                return self.send(FEISHU.status())
            if path == '/api/template.csv':
                return self.send(to_csv([{'日期':'2026-10-01', '渠道':'巨量千川', '商品':'示例商品', '消耗':100,
                                        '归因成交金额':300, '订单数':2, '点击数':40, '曝光数':1500}]),
                                 kind='text/csv; charset=utf-8', filename='AdMatrix-template.csv')
            if path == '/api/export.csv':
                return self.send(to_csv(data.rows), kind='text/csv; charset=utf-8', filename='AdMatrix-data.csv')
            if path == '/api/plan.csv':
                result = data.optimize(query.get('budget', [120000])[0], query.get('objective', ['balanced'])[0], query.get('maxChange', [.2])[0])
                records = [dict(**r, datasetId=data.dataset_id, source=data.source, periodStart=result['period'][0], periodEnd=result['period'][1],
                                filters=json.dumps(data.scope, ensure_ascii=False), note='SCENARIO_ONLY_NOT_CAUSAL') for r in result['allocations']]
                return self.send(to_csv(records), kind='text/csv; charset=utf-8', filename='AdMatrix-scenario.csv')
            # Vite is only needed during development. Built frontend is served here.
            dist = ROOT / 'web' / 'dist'
            target = (dist / unquote(path).lstrip('/')).resolve()
            if not target.is_relative_to(dist.resolve()): return self.send({'error':'无效路径'}, 400)
            if not target.is_file() and not path.startswith('/api/'):
                target = dist / 'index.html'
            if target.is_file(): return self.send(target.read_bytes(), kind=mimetypes.guess_type(target)[0] or 'application/octet-stream')
            return self.send({'error':'未找到页面，请先构建 web 前端。'}, 404)
        except ReviewNotesError as exc:
            return self.review_error(exc)
        except DataError as exc:
            return self.send({'error':str(exc)}, 400)
        except (FeishuReadError, StagingError):
            return self.send({'error':'飞书读取配置或私有暂存不可用。'},400)
        except Exception:
            return self.send({'error':'本地计算失败，请检查数据并重试。'}, 500)

    def do_POST(self):
        global DATA, MATERIALS
        if not self.safe_request(): return
        try:
            path = urlparse(self.path).path
            if path == '/api/review-notes' and urlparse(self.path).query:
                raise DataError('核对记录写入范围须在请求内容中明确提供。')
            if path in ['/api/material-batches/preview', '/api/material-batches/import'] and urlparse(self.path).query:
                raise DataError('素材导入不接受URL筛选；预览须核对完整附件。')
            size = int(self.headers.get('Content-Length', '0'))
            limit = 64 * 1024 if path == '/api/review-notes' or path.startswith('/api/feishu/') else 15 * 1024 * 1024
            if not 0 < size <= limit:
                if path == '/api/review-notes': raise DataError('核对记录请求为空或超过 64 KB。')
                raise DataError('请求为空或超过 15 MB。')
            body = self.rfile.read(size)
            if path in ['/api/material-batches/preview', '/api/material-batches/import']:
                with LOCK: data = DATA
                context = material_context_id(data)
                if (self.headers.get('X-Dataset-Id') != data.dataset_id
                        or self.headers.get('X-Main-Context') != context):
                    raise DataError('主数据版本或来源已变化，请刷新素材复盘后重新预览。')
                filename = unquote(self.headers.get('X-Filename', ''))
                candidate = parse_attachment(body, filename, data.dataset_id)
                with LOCK:
                    if DATA is not data:
                        raise DataError('主数据已变化，请刷新后重新预览素材附件。')
                    current = MATERIALS[1] if MATERIALS is not None and MATERIALS[0] == context else None
                    current_id = current.attachment_id if current is not None else None
                    prune_material_previews()
                    if path.endswith('/preview'):
                        if len(MATERIAL_PREVIEWS) >= 64:
                            del MATERIAL_PREVIEWS[next(iter(MATERIAL_PREVIEWS))]
                        token = secrets.token_urlsafe(24)
                        MATERIAL_PREVIEWS[token] = dict(context=context, attachmentId=candidate.attachment_id,
                                                       replaces=current_id, created=time.monotonic())
                        result = dict(candidate.preview(), available=True, storage='process_memory',
                                      contextId=context, mainSource=data.source, mainFilename=data.filename,
                                      replaceAttachmentId=current_id, previewToken=token, previewExpiresIn=600)
                    else:
                        if self.headers.get('X-Preview-Id') != candidate.attachment_id:
                            raise DataError('文件与预览不一致，请重新预览后导入。')
                        ticket = MATERIAL_PREVIEWS.get(self.headers.get('X-Preview-Token', ''))
                        replaces = self.headers.get('X-Replaces-Attachment') or None
                        if (ticket is None or ticket['context'] != context
                                or ticket['attachmentId'] != candidate.attachment_id
                                or ticket['replaces'] != replaces):
                            raise DataError('素材预览已失效或与文件不一致，请重新预览后导入。')
                        if current_id != candidate.attachment_id:
                            if replaces != current_id:
                                raise DataError('当前素材附件已变化，请重新预览后再替换。')
                            MATERIALS = (context, candidate)
                        result = material_view(data, MATERIALS)
                return self.send(result)
            if path == '/api/import':
                filename = Path(unquote(self.headers.get('X-Filename','report.csv'))).name[:180]
                rows = parse_upload(body, filename)
                imported = Dataset(rows, 'imported', filename)
                summary = imported.summary()
                json.dumps(summary, ensure_ascii=False, allow_nan=False)
                with LOCK:
                    STATE.clear_active()
                    DATA = imported
                return self.send(summary)
            with LOCK: data = DATA
            if path == '/api/review-notes':
                payload = review_json(body)
                with LOCK:
                    data = DATA
                    if 'id' in payload:
                        result = REVIEW_NOTES.update(data, payload)
                    else:
                        audit = None
                        target = payload.get('target')
                        if isinstance(target, dict) and target.get('kind') == 'source':
                            if data.source != 'feishu_snapshot': raise DataError('当前数据没有对应的周报原始采集选区。')
                            captured = STATE.load_snapshot()
                            if captured is None: raise DataError('当前周报原始采集选区不可用。')
                            scoped = data.filtered(payload.get('filters'))
                            audit = review_snapshot(captured[0], data, scope_rows=scoped.rows, scope=scoped.scope)
                        result = REVIEW_NOTES.create(data, payload, audit=audit)
                return self.send(result)
            try: payload = json.loads(body)
            except (ValueError, UnicodeDecodeError): raise DataError('请求 JSON 无效。')
            if not isinstance(payload, dict): raise DataError('请求内容必须是 JSON 对象。')
            if path.startswith('/api/feishu/') and urlparse(self.path).query:
                raise DataError('飞书连接操作不接受 URL 查询参数。')
            if path == '/api/feishu/connection':
                return self.send(FEISHU.configure(payload))
            if path == '/api/feishu/read':
                if set(payload) != {'datasetId'} or payload['datasetId'] != data.dataset_id:
                    raise DataError('底稿已变化，请刷新后读取源表。')
                result = FEISHU.read(material_context_id(data))
                with LOCK:
                    if DATA is not data: raise DataError('读取期间底稿已变化，请重新预览。')
                return self.send(result)
            if path == '/api/feishu/activate':
                if (set(payload) != {'datasetId','runId','confirmed'} or payload['datasetId'] != data.dataset_id
                        or payload['confirmed'] is not True):
                    raise DataError('请先核对当前预览的周期、金额单位与来源，再确认启用。')
                with FEISHU.gate:
                    raw, metadata, imported = FEISHU.candidate(payload['runId'], material_context_id(data))
                    with LOCK:
                        if DATA is not data: raise DataError('底稿已变化，请重新读取。')
                        STATE.save_snapshot(raw, metadata)
                        DATA = imported
                return self.send(imported.summary())
            if path == '/api/feishu-snapshot':
                if set(payload) - {'tsv', 'filename', 'title', 'url', 'captured_at', 'year', 'only_period'}:
                    raise DataError('快照请求字段无效。')
                if not {'tsv', 'filename', 'title', 'url', 'captured_at'} <= set(payload):
                    raise DataError('快照须提供原始 TSV、文件名、标题、来源链接和采集时间。')
                tsv = payload.get('tsv')
                if not isinstance(tsv, str): raise DataError('快照须提供原始 TSV 文字。')
                try:
                    raw = tsv.encode('utf-8')
                except UnicodeEncodeError:
                    raise DataError('快照 TSV 包含无效 Unicode 字符。')
                metadata = {k: v for k, v in payload.items() if k != 'tsv'}
                imported = PeriodDataset.from_tsv(raw, **metadata)
                summary = imported.summary()
                json.dumps(summary, ensure_ascii=False, allow_nan=False)
                with LOCK:
                    STATE.save_snapshot(raw, metadata)
                    DATA = imported
                return self.send(summary)
            if path == '/api/demo':
                with LOCK:
                    STATE.clear_active()
                    DATA = Dataset()
                return self.send(DATA.summary())
            if path == '/api/demo-weekly':
                if set(payload) != {'datasetId'} or payload['datasetId'] != data.dataset_id:
                    raise DataError('演示底稿版本已变化，请刷新后再试。')
                if data.source != 'demo':
                    raise DataError('周报示例仅从初始合成演示载入，不替换你的工作文件。')
                raw = (ROOT / 'release-evidence/demo_weekly.tsv').read_bytes()
                metadata = json.loads((ROOT / 'release-evidence/demo_metadata.json').read_text())
                imported = PeriodDataset.from_tsv(raw, **metadata)
                with LOCK:
                    if DATA is not data: raise DataError('当前底稿已变化，请刷新后再试。')
                    STATE.save_snapshot(raw, metadata)
                    DATA = imported
                return self.send(imported.summary())
            if path == '/api/budget-draft':
                result = budget_draft(data, payload)
                result['scenarioComparison'] = compare_budget_scenarios(result)
                with LOCK:
                    if DATA is not data:
                        raise DataError('数据已变化，请刷新后重新核对人工草案。')
                return self.send(result)
            if path == '/api/contract':
                if payload.get('datasetId') != data.dataset_id:
                    raise DataError('待确认的数据版本已变化，请刷新后核对当前报表。')
                updated = data.with_contract({k: v for k,v in payload.items() if k != 'datasetId'})
                with LOCK:
                    if DATA is not data:
                        raise DataError('数据已变更，请刷新后重新确认口径。')
                    DATA = updated
                return self.send(updated.summary())
            root_for_query = data
            if path in ['/api/ask', '/api/optimize']:
                data = data.filtered(payload.get('filters'))
            if path == '/api/ask':
                if 'datasetId' in payload and payload['datasetId'] != data.dataset_id:
                    return self.send({'error': '数据版本已变化，请刷新工作台后重新查询。', 'code': 'DATASET_CHANGED'}, 409)
                parser = payload.get('parser', 'rules')
                if parser not in ('rules', 'model'):
                    raise DataError('请选择本地规则或模型理解。')
                result = MODEL.ask(data, payload.get('question','')) if parser == 'model' else data.ask(payload.get('question',''))
                try:
                    memory = REVIEW_NOTES.revenue_disclosure_memory(root_for_query, payload.get('filters'), result)
                    if memory:
                        result['reviewMemory'] = memory
                except ReviewNotesError:
                    # A private notebook problem does not invalidate a freshly computed answer.
                    pass
                with LOCK:
                    if DATA is not root_for_query:raise DataError('数据版本已变化，请重新查询；旧版本结果未显示。')
                return self.send(result)
            if path == '/api/optimize': return self.send(data.optimize(payload.get('budget'), payload.get('objective','balanced'), payload.get('maxChange',.2)))
            return self.send({'error':'未知接口'}, 404)
        except ReviewNotesError as exc:
            return self.review_error(exc)
        except DataError as exc:
            return self.send({'error':str(exc)}, 400)
        except FeishuReadError as exc:
            return self.send({'error':str(exc),'category':exc.category}, 503 if exc.retryable else 400)
        except StagingError:
            return self.send({'error':'飞书读取暂存不可用，请重新读取并预览。'},400)
        except Exception:
            return self.send({'error':'导入或计算失败，请检查数据；当前已加载数据保持不变。'}, 500)


if __name__ == '__main__':
    port = int(os.environ.get('ADMATRIX_PORT', '8765'))
    print(f'星衡 AdMatrix · http://127.0.0.1:{port} · 本地单用户 POC', flush=True)
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()
