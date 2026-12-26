"""Calendar projections use a single record for a symbol-linked report decision."""
from unittest.mock import patch

from lab_case import ServiceCase

from equity_agent_lab.workbench.calendar_view import put_deadline
from equity_agent_lab.workbench.store import Conflict


class CalendarTests(ServiceCase):
    def setUp(self):
        super().setUp()
        clock = patch('equity_agent_lab.workbench.store.now', return_value='2025-01-20T16:01:00+00:00')
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.fields = {'title': '核验均线', 'report_id': 'f'*64, 'due_on': '2025-01-21', 'symbol': '600001.SH'}

    def rows(self, scope='all'):
        result = self.api.get('/api/calendar', params={'scope': scope})
        result.raise_for_status()
        return result.json()['items']

    def test_shared_identity_and_closure(self):
        event = put_deadline(self.store, 'viewpoint', 'a', **self.fields)
        self.assertEqual(self.rows('research'), self.rows('stock'))
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.rows()[0]['status'], 'today')
        with self.assertRaises(Conflict):
            put_deadline(self.store, 'viewpoint', 'a', **self.fields)
        self.clock.return_value = '2025-01-21T16:00:00+00:00'
        self.assertEqual(self.rows()[0]['status'], 'late')
        put_deadline(self.store, 'viewpoint', 'a', **self.fields, rev=event['rev'], done=True)
        for scope in ('all', 'research', 'stock'):
            self.assertEqual([(r['id'],r['status']) for r in self.rows(scope)], [(event['id'], 'done')])
        with self.assertRaises(Conflict):
            put_deadline(self.store, 'viewpoint', 'a', **self.fields, rev=2)

    def test_scopes_validation_and_rollback(self):
        for field in ({'due_on': '2025-02-29'}, {'symbol': None}, {'title': ' '},{'report_id': '#events'}):
            with self.assertRaises(ValueError):
                put_deadline(self.store, 'stock', 'a', **dict(self.fields, **field))
        with self.store.atomic(dry_run=True) as writer:
            put_deadline(writer, 'stock', 'a', **self.fields)
        self.assertEqual(self.rows(), [])
        put_deadline(self.store, 'stock', 'a', **self.fields)
        put_deadline(self.store, 'viewpoint', 'a', **dict(self.fields,symbol=None))
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual([x['kind'] for x in self.rows('stock')], ['个股观察'])
        self.assertEqual([x['kind'] for x in self.rows('research')], ['观点复核'])
        self.assertEqual(self.api.get('/api/calendar?scope=network').status_code, 422)
        self.assertEqual(self.api.get('/api/calendar',headers={'X-Lab-Token':''}).status_code, 403)

    def test_legacy_catalyst_and_thesis(self):
        def post(path, body):
            result = self.api.post('/api/' + path,json=body)
            result.raise_for_status()
            return result.json()
        watch = post('watch',{'symbol': '600001','reason': '测试','metrics': ['price'],'invalid_if': '不满足'})
        thesis = post('theses',{'request_id': 'case','title': '复核','hypothesis': '增长','invalid_if': '下跌',
                      'origin': {'kind': 'watch','id': watch['id'],'version': 1}, 'review_on': '2025-01-22',
                      'support': [],'opposition': [],'support_gap': '无','opposition_gap': '无','authorized': True})
        event = {'thesis_id': thesis['id'],'date': '2025-01-21','kind': 'catalyst','text': '验证收入',
                 'source': '合成','authorized': True}
        plan = post('events',event)['item']
        self.assertEqual(self.rows('stock'), self.rows('research'))
        self.assertEqual([r['status'] for r in self.rows()],['today','future'])
        post('events',dict(event,kind='neutral',text='无变化',catalyst_id=plan['id']))
        self.assertEqual([r['status'] for r in self.rows()],['future','done','done'])
