"""Mock-only model adapter and disclosure boundary tests; no real keys/network."""
import copy
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError, URLError

from test_question_semantics import synthetic_dataset
from ark_model import ArkPlanner, ARK_BASE, canonical_question, validate_plan
from core import DataError


FAKE_KEY = 'test-only-not-a-real-credential-12345678'


def plan(**changes):
    p = dict(intent='aggregate', groupBy='channel', metrics=['spend'], filters={},
             sortDirection='desc', unsupported=[], clarification=None)
    p.update(changes)
    if (p['intent'] == 'missing' or p['groupBy'] == 'period') and 'sortDirection' not in changes:p['sortDirection']='asc'
    return p


class Reply:
    def __init__(self, payload):self.payload = json.dumps(payload).encode()
    def __enter__(self):return self
    def __exit__(self, *args):pass
    def read(self, limit):return self.payload[:limit]


class Opener:
    def __init__(self, p=None, error=None, usage=None, finish='stop'):
        self.plan = p if p is not None else plan();self.error=error;self.requests=[]
        self.usage=usage if usage is not None else dict(prompt_tokens=20,completion_tokens=10,total_tokens=30)
        self.finish=finish
    def open(self, request, timeout):
        self.requests.append(request)
        if self.error:raise self.error
        return Reply(dict(choices=[dict(finish_reason=self.finish,message=dict(content=json.dumps(self.plan)))],usage=self.usage))


class ArkModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.config=self.root/'ark_model.json'
        self.config.write_text(json.dumps(dict(apiKey=FAKE_KEY,baseUrl=ARK_BASE,model='test-model',enabled=True)))
        self.config.chmod(0o600);self.data=synthetic_dataset()
    def tearDown(self):self.tmp.cleanup()
    def client(self, opener=None, **kw):return ArkPlanner(self.root,opener=opener or Opener(),**kw)

    def test_local_arithmetic_is_unchanged_and_status_never_contains_key(self):
        op=Opener(plan(metrics=['spend','revenue'],groupBy='product'));client=self.client(op)
        before=copy.deepcopy(self.data.rows)
        result=client.ask(self.data,'帮我按商品整理花费和成交')
        self.assertEqual(result['table'][0]['spend'],210)
        self.assertIsNone(result['table'][0]['revenue'])
        self.assertEqual(result['table'][0]['sourceRows'],[2,3,4,5,6,7])
        self.assertTrue(result['modelUnderstanding']['localCalculation'])
        self.assertFalse(result['modelUnderstanding']['sentReportValues'])
        self.assertEqual(self.data.rows,before)
        self.assertNotIn(FAKE_KEY,json.dumps(client.status()))
        self.assertEqual(client.status()['usage']['reportedTokens'],30)

    def test_model_payload_contains_no_report_values_source_urls_or_rows(self):
        op=Opener();self.client(op).ask(self.data,'钱花在哪了')
        req=op.requests[0];body=json.loads(req.data)
        prompt=json.loads(body['messages'][1]['content'])
        self.assertEqual(set(prompt),{'question','entities','fields'})
        self.assertEqual(req.full_url,ARK_BASE+'/chat/completions')
        for forbidden in ('sourceRows','source_row','question-semantics','capturedAt','knownRevenue','datasetId','apiKey'):
            self.assertNotIn(forbidden,req.data.decode())
        self.assertEqual(body['max_tokens'],512)

    def test_missing_and_known_zero_keep_local_meaning(self):
        result=self.client(Opener(plan(intent='missing',metrics=['revenue']))).ask(self.data,'成交没填的工具帮我找出来')
        self.assertEqual(result['queryPlan']['intent'],'missing')
        self.assertEqual([r['channel'] for r in result['table']],['AD'])
        self.assertEqual(result['table'][0]['missingSourceRows'],[3])

    def test_kimi_uses_provider_required_temperature(self):
        config=json.loads(self.config.read_text());config['model']='kimi-k3-1-pro-261024'
        self.config.write_text(json.dumps(config));op=Opener()
        self.client(op).ask(self.data,'钱花在哪了')
        self.assertEqual(json.loads(op.requests[0].data)['temperature'],.6)

    def test_model_cannot_change_group_or_infer_period_group_from_filter(self):
        for q,p in [('按商品汇总花费',plan(groupBy='channel')),
                    ('按工具汇总花费',plan(groupBy='product')),
                    ('花费',plan(groupBy='period')),
                    ('按商品和工具一起交叉统计花费',plan(groupBy='product'))]:
            with self.assertRaises(DataError):self.client(Opener(p)).ask(self.data,q)

    def test_scope_stays_with_current_filtered_rows(self):
        result=self.client().ask(self.data.filtered({'channel':'豆荚'}),'花了多少钱')
        self.assertEqual(result['evidence']['sourceRows'],[2,6])
        self.assertEqual(result['table'][0]['spend'],60)

    def test_unsupported_requests_never_call_provider(self):
        for q in ['预测明天利润','每天的消耗','不要AD，其他的花费','ROAS最高是多少','删除报表']:
            op=Opener()
            with self.assertRaises(DataError):self.client(op).ask(self.data,q)
            self.assertEqual(op.requests,[])

    def test_plan_cannot_invent_or_drop_entities(self):
        for q,p in [('AD花费',plan()),('花费',plan(filters={'channel':'AD'})),
                    ('AD和合约的花费',plan(filters={'channel':'AD'}))]:
            with self.assertRaises(DataError):self.client(Opener(p)).ask(self.data,q)

    def test_plan_cannot_invent_drop_or_change_dates(self):
        for q,p in [('消耗',plan(filters={'start':'2026-01-05','end':'2026-01-11'})),
                    ('2026-01-05至2026-01-11消耗',plan()),
                    ('1.5-1.11消耗',plan())]:
            with self.assertRaises(DataError):self.client(Opener(p)).ask(self.data,q)

    def test_explicit_period_and_entity_are_compiled_and_locally_verified(self):
        p=plan(filters={'channel':'AD','start':'2026-01-05','end':'2026-01-11'})
        result=self.client(Opener(p)).ask(self.data,'AD在2026-01-05至2026-01-11花了多少钱')
        self.assertEqual(result['table'][0]['spend'],20)
        self.assertEqual(result['evidence']['sourceRows'],[3])

    def test_omitted_metrics_or_missing_intent_are_rejected(self):
        for q,p in [('花费和成交',plan()),('成交没填的',plan(metrics=['revenue']))]:
            with self.assertRaises(DataError):self.client(Opener(p)).ask(self.data,q)

    def test_unsupported_period_sort_cannot_silently_turn_into_ascending(self):
        with self.assertRaises(DataError):
            self.client(Opener(plan(groupBy='period',sortDirection='desc'))).ask(self.data,'按周查询花费')

    def test_unspecified_sort_uses_same_default_as_local_rules(self):
        result=self.client(Opener(plan(sortDirection='asc'))).ask(self.data,'各渠道的花费是多少？')
        self.assertEqual(result['table'],self.data.ask('各渠道的花费是多少？')['table'])
        self.assertEqual(result['queryPlan']['sort']['direction'],'desc')

    def test_model_cannot_reverse_explicit_sort(self):
        for question,direction in [('各渠道花费从低到高','desc'),('各渠道花费降序','asc')]:
            with self.assertRaises(DataError):
                self.client(Opener(plan(sortDirection=direction))).ask(self.data,question)

    def test_generated_sql_unknown_fields_malformed_types_and_clarification_are_rejected(self):
        for changes in [dict(groupBy=['channel']),dict(intent=['aggregate']),dict(metrics=['profit']),
                        dict(filters={'sql':'select *'}),dict(unsupported=['不清楚']),
                        dict(clarification='要看哪期？'),dict(intent='missing',metrics=['searchRoi'])]:
            with self.assertRaises(DataError):self.client(Opener(plan(**changes))).ask(self.data,'花费')
        p=plan();p['sql']='select *'
        with self.assertRaises(DataError):self.client(Opener(p)).ask(self.data,'花费')

    def test_key_permissions_symlinks_and_unapproved_hosts_are_rejected(self):
        self.config.chmod(0o644)
        with self.assertRaises(DataError):self.client().ask(self.data,'花费')
        self.config.chmod(0o600)
        data=json.loads(self.config.read_text());data['baseUrl']='https://example.invalid/v1'
        self.config.write_text(json.dumps(data))
        with self.assertRaises(DataError):self.client().ask(self.data,'花费')
        self.config.rename(self.root/'real-config');self.config.symlink_to(self.root/'real-config')
        self.assertEqual(self.client().status()['state'],'config_error')

    def test_http_failure_does_not_echo_provider_body_or_secret(self):
        err=HTTPError(ARK_BASE,403,FAKE_KEY,{},io.BytesIO(FAKE_KEY.encode()))
        client=self.client(Opener(error=err))
        with self.assertRaises(DataError) as ctx:client.ask(self.data,'花费')
        self.assertNotIn(FAKE_KEY,str(ctx.exception));self.assertEqual(client.status()['usage']['unreportedRequests'],1)

    def test_truncation_is_not_executed_and_usage_is_still_counted(self):
        client=self.client(Opener(finish='length'))
        with self.assertRaises(DataError):client.ask(self.data,'花费')
        self.assertEqual(client.status()['tokensUsed'],30)

    def test_single_flight_and_hourly_request_guard(self):
        op=Opener();client=self.client(op,clock=lambda:100)
        client.gate.acquire()
        with self.assertRaises(DataError):client.ask(self.data,'花费')
        client.gate.release()
        client.calls=[99]*20
        with self.assertRaises(DataError):client.ask(self.data,'花费')
        self.assertEqual(op.requests,[])

    def test_no_config_is_unconfigured_without_network(self):
        self.config.unlink();op=Opener();client=self.client(op)
        self.assertFalse(client.status()['configured'])
        with self.assertRaises(DataError):client.ask(self.data,'花费')
        self.assertEqual(op.requests,[])
