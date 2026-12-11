import queue,threading,unittest
from core import History
from worker import Worker


class FakeSite:
    def __init__(self):
        self.calls=[]
        self.fail=False

    def submit(self, slug, auth, cancelled):
        self.calls.append(auth)
        return 'ZZZZZ'

    def add_item(self,item,auth,cancelled,mark_sent):
        mark_sent()
        self.calls.append((item,auth))
        if self.fail:raise TimeoutError('no response')


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.w=Worker(queue.Queue(),queue.Queue(),threading.Event(),gateway=FakeSite())
        self.w.second_gateway=FakeSite()
        self.w.history=History(':memory:')
        self.addCleanup(self.w.history.close)
        self.cfg=dict(nickname='Player',project='class-rpg',dual_accounts=True,session=1)

    def send(self,*codes):
        for code in codes:self.w.submit(code,self.cfg)

    def test_alternate_duplicates_and_restart(self):
        self.send('AAAAA','AAAAA','BBBBB','CCCCC')
        self.cfg['session']=2
        self.send('BBBBB','DDDDD','EEEEE')
        self.assertEqual(self.w.gateway.calls,['AAAAA','CCCCC','DDDDD'])
        self.assertEqual(self.w.second_gateway.calls,['BBBBB','EEEEE'])

    def test_batch_and_repeat(self):
        self.cfg['stash']=True
        self.send('A'*12,'A'*12,'B'*12,'C'*30,'C'*30,'D'*12,'E'*30)
        self.assertEqual(self.w.gateway.calls,[('A'*12,'C'*30),('B'*12,'C'*30)])
        self.assertEqual(self.w.second_gateway.calls,[('D'*12,'E'*30)])

    def test_uncertain_stops_batch(self):
        self.cfg['stash']=True
        self.w.gateway.fail=True
        self.send('A'*12,'B'*12,'C'*30,'D'*12,'E'*30)
        self.assertEqual(len(self.w.gateway.calls),1)
        self.assertFalse(self.w.second_gateway.calls)
        self.w.gateway.fail=False
        self.w.submit('C'*30,self.cfg,retry=True)
        self.assertEqual(self.w.gateway.calls[-1],('B'*12,'C'*30))
        self.assertEqual(self.w.next_slot,1)
