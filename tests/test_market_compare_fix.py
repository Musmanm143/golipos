"""Market-compare fix round (2026-12-15): audit ki baqi doable kamiyan.

F-key map dono versions mein ek jaisa, backup catch-up + stale warning,
catalogue barcode column (khali, invent nahi), price-verify queue.
"""
import csv
import os
import tempfile
import unittest
from datetime import datetime, timedelta

from core import PharmacyDB

APP = open(os.path.join(os.path.dirname(__file__), '..', 'app.py'),
           encoding='utf-8').read()
DATA = os.path.join(os.path.dirname(__file__), '..', 'data',
                    'pakistan_medicines.csv')


class FKeyParityTest(unittest.TestCase):
    def test_fkey_map_firebase_jaisa(self):
        # F4 discount %/Rs toggle, F5 customer, F6 aakhri line qty
        self.assertIn("document.activeElement===$('#disc')?$('#discRs'):$('#disc')", APP)
        self.assertIn("else if(e.key==='F5'){e.preventDefault();$('#cust').focus()}", APP)
        self.assertIn("else if(e.key==='F6')", APP)
        self.assertIn("querySelectorAll('[data-qtyin]')", APP)
        self.assertIn("Customer (required for udhaar)')} <kbd>F5</kbd>", APP)


class BackupCatchupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        self.db.set_setting('auto_backup', '1')
        self.db.set_setting('auto_backup_time', '21:00')

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    def test_miss_shuda_backup_subah_catchup(self):
        # Kal se pehle ka aakhri backup, aaj subah 9 baje (due 21:00)
        do_din_pehle = (datetime.now() - timedelta(days=2)).date().isoformat()
        self.db.set_setting('last_auto_backup_date', do_din_pehle)
        subah = datetime.now().replace(hour=9, minute=0)
        path = self.db.auto_backup_if_due(self.tmp.name, now=subah)
        self.assertIsNotNone(path)
        self.assertTrue(os.path.isfile(path))

    def test_kal_backup_ho_to_subah_due_nahi(self):
        kal = (datetime.now() - timedelta(days=1)).date().isoformat()
        self.db.set_setting('last_auto_backup_date', kal)
        subah = datetime.now().replace(hour=9, minute=0)
        self.assertIsNone(self.db.auto_backup_if_due(self.tmp.name, now=subah))

    def test_dashboard_backup_stale_warning_flag(self):
        self.assertTrue(self.db.dashboard()['backup_stale'])  # kabhi nahi hua
        self.db.set_setting('last_backup_at', datetime.now().isoformat())
        self.assertFalse(self.db.dashboard()['backup_stale'])


class BarcodeColumnTest(unittest.TestCase):
    def test_catalogue_barcode_column_khali(self):
        with open(DATA, newline='', encoding='utf-8') as fh:
            rows = list(csv.DictReader(fh))
        self.assertIn('barcode', rows[0])
        self.assertGreaterEqual(len(rows), 2765)
        self.assertEqual(sum(1 for r in rows if (r['barcode'] or '').strip()), 0)
        self.assertEqual(sum(1 for r in rows if r['price_verified'] == '1'), 0)


class PriceQueueUiTest(unittest.TestCase):
    def test_stock_screen_price_queue_filter(self):
        self.assertIn('id="sPriceQueue"', APP)
        self.assertIn('data-pv=', APP)


if __name__ == '__main__':
    unittest.main()
