from database import managed_db
import sqlite3,unittest
from arsavslutning import closing_checklist
from rekneskap import init_ledger,Ledger
from pathlib import Path
from tempfile import TemporaryDirectory
class ChecklistTests(unittest.TestCase):
 def test_next_year_post_preserves_checks_and_backdated_post_invalidates_them(self):
  with TemporaryDirectory() as temp:
   path=Path(temp)/'test.db'
   def db():
    c=sqlite3.connect(path);c.row_factory=sqlite3.Row;return c
   init_ledger(db)
   ledger=Ledger(db)
   ledger.opening(2026,{'bank':'100'},'','Test','test','opening')
   def post(day,key):
    ledger.post(dict(kind='income',day=day,amount='1',account='bank',category='membership',public_text='Test',evidence_note='Test'),'test',key)
   # Ein gammal kontroll kan ha eit globalt postnummer frå neste år.
   post('2027-01-01','next-year-before-check')
   for account,value in [('bank','100'),('vipps','0'),('private','0')]:
    ledger.reconcile(2026,'2026-12-31',account,value,'','Test','test')
   post('2027-01-02','next-year-after-check')
   with managed_db(db) as c:
    self.assertTrue(closing_checklist(c,2026)['ready'])
   ledger.year_state(2026,True,'Avstemt','test')
   ledger.year_state(2026,False,'Rette gammal post','test')
   post('2026-12-30','backdated')
   with managed_db(db) as c:
    self.assertFalse(closing_checklist(c,2026)['ready'])
   with self.assertRaises(ValueError):
    ledger.year_state(2026,True,'Avstemt','test')
 def test_latest_difference_and_changed_journal_cannot_look_complete(self):
  with TemporaryDirectory() as temp:
   path=Path(temp)/'test.db'
   def db():
    c=sqlite3.connect(path);c.row_factory=sqlite3.Row;return c
   init_ledger(db);ledger=Ledger(db);ledger.opening(2026,{'bank':'100'},'','Test','test','opening')
   for account,value in [('bank','100'),('vipps','0'),('private','0')]:ledger.reconcile(2026,'2026-12-31',account,value,'','Test','test')
   with managed_db(db) as c:self.assertTrue(closing_checklist(c,2026)['ready'])
   ledger.reconcile(2026,'2026-12-31','bank','99','','Test','test')
   with managed_db(db) as c:
    state=closing_checklist(c,2026);self.assertFalse(state['ready']);self.assertEqual(state['rows'][0]['state'],'difference')
   ledger.reconcile(2026,'2026-12-31','bank','100','','Test','test')
   ledger.post(dict(kind='income',day='2026-02-01',amount='1',account='bank',category='membership',public_text='Test',evidence_note='Test'),'test','post')
   with managed_db(db) as c:
    state=closing_checklist(c,2026);self.assertFalse(state['ready']);self.assertEqual(state['rows'][0]['state'],'stale')
