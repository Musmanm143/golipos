"""Speed rush 2026-12-15: purani history par counter hang na ho.

30,000 purane bill par 10-item bill index baghair 20 second tak atka tha
(search har match par poori sale_items scan karti thi). Ye test index
ki maujoodgi + aged search/barcode ki hadd bandhta hai.
Report: files/red-team-speed-test-2026-12-15.md
"""
import os, sys, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, seed_demo, import_bundled_catalogue


class SpeedRushTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        import_bundled_catalogue(self.db)
        self.counter = self.db.login(2, '2222')

    def tearDown(self):
        self.tmp.cleanup()

    def test_counter_index_maujood(self):
        names = {r['name'] for r in self.db.q(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        for idx in ('idx_med_barcode', 'idx_batches_med', 'idx_sale_items_med',
                    'idx_sale_items_sale', 'idx_sales_created', 'idx_khata_party'):
            self.assertIn(idx, names)

    def test_barcode_exact_only_aur_tez(self):
        med = self.db.one("SELECT id FROM medicines WHERE demo=1 LIMIT 1")
        self.db.conn.execute(
            "UPDATE medicines SET barcode='896400123456' WHERE id=?", (med['id'],))
        self.db.conn.commit()
        t = time.perf_counter()
        hit = self.db.by_barcode('896400123456')
        self.assertLess(time.perf_counter() - t, 0.5)
        self.assertEqual(hit['id'], med['id'])
        self.assertIn('stock_units', hit)
        # aadha barcode kabhi match nahi (ghalat dawaai rok)
        self.assertIsNone(self.db.by_barcode('89640012345'))
        self.assertIsNone(self.db.by_barcode(''))

    def test_aged_history_search_hang_nahi(self):
        # 5,000 purane bill / 15,000 lines — search phir bhi foran
        batch = self.db.one("SELECT id, medicine_id FROM batches LIMIT 1")
        self.db.conn.executemany(
            "INSERT INTO sales(staff_id,created_at,subtotal,discount_pct,"
            "discount_amount,total,paid,payment_method) "
            "VALUES(2,'2026-01-01T10:00:00',300,0,0,300,300,'cash')",
            [()] * 5000)
        self.db.conn.executemany(
            "INSERT INTO sale_items(sale_id,medicine_id,batch_id,qty_units,"
            "unit_price,cost_per_unit,line_total) VALUES(?,?,?,?,10,3,30)",
            [(sid, batch['medicine_id'], batch['id'], 10)
             for sid in range(1, 5001) for _ in range(3)])
        self.db.conn.commit()
        t = time.perf_counter()
        for q in ('a', 'ab', 'pan', 'para', 'demo'):
            self.db.search_medicines(q)
        self.assertLess(time.perf_counter() - t, 2.0,
                        'aged search sust — index/query dekhein')


if __name__ == '__main__':
    unittest.main()
