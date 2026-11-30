"""Isolated synthetic upstream -> HTTP preview -> activation -> local question flow."""
import copy
import csv
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from test_period_data import METADATA, payload
from test_decision_tools import source_rows
from feishu_connection import FeishuConnection
from feishu_readonly import FeishuReadError
from feishu_staging import StagingError
from local_state import LocalState
from period_data import PeriodDataset
from core import DataError

FAKE_TOKEN='synthetic-approved-read-token-0000000000'


def settings():
    return dict(title='独立合成 API 周报',url='https://synthetic.feishu.cn/sheets/testsheet',
                year=2026,onlyPeriod='1.5-1.11',documentId='',blockId='',
                spreadsheetToken='testsheet',sheetId='tab01',range='A7:S11',tokenKind='tenant')


class Upstream:
    calls=0
    complete=True
    reflected=False
    def __init__(self,token,*,limits):self.stats={'requests':4};self.token=token
    def stage_read(self,*args,**kwargs):
        type(self).calls+=1
        rows=list(csv.reader(io.StringIO(payload(source_rows()).decode('utf-8-sig')),delimiter='\t'))
        return dict(status='staged',source={'kind':'spreadsheet'},
                    read=dict(complete=self.complete,consistencyVerified=True,rowDimensionDeclared=True,
                              formattedValues=rows,formattedRevision='0',warningCodes=[]),
                    privateResponses={'reflection':self.token} if self.reflected else {},activation=False)


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.private=(Path(self.tmp.name)/'private').resolve()
        self.client=FeishuConnection(self.private,client_factory=Upstream)
        Upstream.calls=0;Upstream.complete=True;Upstream.reflected=False
    def tearDown(self):self.tmp.cleanup()
    def configure(self):return self.client.configure({'settings':settings(),'accessToken':FAKE_TOKEN})

    def test_missing_authorization_does_not_call_network_or_write(self):
        self.assertEqual(self.client.status()['state'],'unconfigured')
        with self.assertRaises(DataError):self.client.read('base')
        self.assertEqual(Upstream.calls,0)
        self.assertFalse(self.private.exists())

    def test_secret_is_private_and_not_returned(self):
        status=self.configure()
        self.assertNotIn(FAKE_TOKEN,json.dumps(status))
        self.assertEqual(stat.S_IMODE((self.private/'feishu_connection.json').stat().st_mode),0o600)
        self.assertEqual(stat.S_IMODE(self.private.stat().st_mode),0o700)
        status=self.client.configure({'settings':settings(),'accessToken':''})
        self.assertTrue(status['tokenConfigured'])

    def test_model_key_is_not_sent_to_feishu(self):
        with self.assertRaises(DataError):
            self.client.configure({'settings':settings(),'accessToken':'ark-synthetic-model-credential-not-for-feishu'})
        self.assertEqual(Upstream.calls,0)

    def test_preview_retains_current_snapshot_then_restores_api_provenance(self):
        self.configure()
        state=LocalState(self.private)
        state.save_snapshot(payload(source_rows()),dict(METADATA,filename='synthetic-week.tsv'))
        original=state.path.read_bytes()
        preview=self.client.read('base')
        self.assertEqual(state.path.read_bytes(),original)
        self.assertTrue(preview['canActivate'])
        self.assertEqual(preview['sourceRevision'],'0')
        raw,metadata,data=self.client.candidate(preview['runId'],'base')
        self.assertEqual(data.provenance['kind'],'official_feishu_api_snapshot')
        self.assertEqual(data.provenance['sourceRowCoordinates']['2'],8)
        state.save_snapshot(raw,metadata)
        saved=state.load_snapshot()
        restored=PeriodDataset.from_tsv(saved[0],**saved[1])
        self.assertEqual(restored.dataset_id,data.dataset_id)
        self.assertEqual(restored.summary()['rows'],4)
        self.assertNotIn(FAKE_TOKEN,json.dumps(preview))

    def test_failed_integrity_cannot_be_activated(self):
        self.configure();Upstream.complete=False
        preview=self.client.read('base')
        self.assertFalse(preview['canActivate'])
        with self.assertRaises(DataError):self.client.candidate(preview['runId'],'base')

    def test_old_config_and_old_dataset_invalidate_preview(self):
        self.configure();preview=self.client.read('base')
        with self.assertRaises(DataError):self.client.candidate(preview['runId'],'another-base')
        self.configure()
        with self.assertRaises(DataError):self.client.candidate(preview['runId'],'base')

    def test_credentials_reflected_by_upstream_are_not_staged(self):
        self.configure();Upstream.reflected=True
        with self.assertRaises(StagingError):self.client.read('base')

    def test_symlink_credentials_are_refused(self):
        self.configure();path=self.private/'feishu_connection.json'
        path.rename(self.private/'saved.json');path.symlink_to(self.private/'saved.json')
        self.assertEqual(self.client.status()['state'],'config_error')
        with self.assertRaises(DataError):self.client.read('base')


class ConnectionHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();private=(Path(self.tmp.name)/'private').resolve()
        root=Path(__file__).resolve().parents[1]
        spec=importlib.util.spec_from_file_location('admatrix_connection_test_app',root/'server/app.py')
        self.app=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,{'ADMATRIX_PRIVATE_DIR':str(private)}):spec.loader.exec_module(self.app)
        self.app.FEISHU=FeishuConnection(private,client_factory=Upstream)
        Upstream.complete=True;Upstream.reflected=False;Upstream.calls=0
        self.server=self.app.ThreadingHTTPServer(('127.0.0.1',0),self.app.Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
        self.base='http://127.0.0.1:'+str(self.server.server_port)
    def tearDown(self):
        self.server.shutdown();self.server.server_close();self.thread.join();self.tmp.cleanup()
    def request(self,path,body=None):
        raw=None if body is None else json.dumps(body).encode()
        try:
            with urlopen(Request(self.base+path,data=raw,headers={'Content-Type':'application/json'}),timeout=3) as r:
                return r.status,json.load(r)
        except HTTPError as error:return error.code,json.loads(error.read())
    def preview(self):
        _,self.initial=self.request('/api/summary')
        status,cfg=self.request('/api/feishu/connection',{'settings':settings(),'accessToken':FAKE_TOKEN})
        self.assertEqual(status,200,cfg)
        status,preview=self.request('/api/feishu/read',{'datasetId':self.initial['datasetId']})
        self.assertEqual(status,200,preview)
        return preview

    def test_read_preview_activate_question_graph_and_budget(self):
        preview=self.preview()
        _,still=self.request('/api/summary');self.assertEqual(still['datasetId'],self.initial['datasetId'])
        status,active=self.request('/api/feishu/activate',dict(datasetId=self.initial['datasetId'],runId=preview['runId'],confirmed=True))
        self.assertEqual(status,200,active)
        self.assertEqual(active['provenance']['kind'],'official_feishu_api_snapshot')
        status,answer=self.request('/api/ask',dict(datasetId=active['datasetId'],parser='rules',question='各渠道消耗'))
        self.assertEqual(status,200,answer)
        self.assertEqual(answer['evidence']['datasetId'],active['datasetId'])
        status,graph=self.request('/api/knowledge-graph');self.assertEqual(status,200,graph)
        self.assertEqual(graph['rootDatasetId'],active['datasetId'])
        status,budget=self.request('/api/budget-draft',dict(datasetId=active['datasetId'],totalBudget='100',mode='historical_share'))
        self.assertEqual(status,200,budget)
        self.assertEqual(budget['allocatedCents'],10000)
        _,connection=self.request('/api/feishu/connection');self.assertNotIn(FAKE_TOKEN,json.dumps(connection))

    def test_activation_requires_explicit_confirmation_and_same_root(self):
        preview=self.preview()
        for changes in [dict(confirmed=False),dict(datasetId='changed')]:
            body=dict(datasetId=self.initial['datasetId'],runId=preview['runId'],confirmed=True);body.update(changes)
            self.assertEqual(self.request('/api/feishu/activate',body)[0],400)
        _,after=self.request('/api/summary');self.assertEqual(after['datasetId'],self.initial['datasetId'])

    def test_read_error_preserves_current_snapshot(self):
        self.preview();before=self.app.DATA
        with patch.object(Upstream,'stage_read',side_effect=FeishuReadError('denied',403)):
            status,result=self.request('/api/feishu/read',{'datasetId':self.initial['datasetId']})
        self.assertEqual(status,400,result)
        self.assertEqual(result['category'],'denied')
        self.assertIs(self.app.DATA,before)


if __name__=='__main__':unittest.main()
