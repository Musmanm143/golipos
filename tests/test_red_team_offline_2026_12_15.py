"""Red-team offline hissa 2 (2026-12-15): todne ki koshishon ke fix.

Har test asal hamla hai jo pehle kamyab hua tha: duplicate return
refund double, NaN/Infinity bill, garbage expiry sale, ghost customer
udhaar, zero/negative price bill, duplicate barcode, licence settings
tamper, crafted/trigger backup restore, counter RBAC leak (munafa/
cost), held bill doosre ka delete, PIN brute rate.
"""
import io, os, sqlite3, sys, tempfile, unittest, zipfile
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, PosError, seed_demo

def exp(days): return (date.today() + timedelta(days=days)).isoformat()

class RedTeamCoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.counter = self.db.login(2, '2222')
    def tearDown(self): self.tmp.cleanup()
    def stock(self, mid=1):
        return self.db.one(
            "SELECT COALESCE(SUM(qty_units),0) s FROM batches "
            "WHERE medicine_id=?", (mid,))['s']

    def test_duplicate_return_lines_refund_double_nahi(self):
        sale = self.db.create_sale(self.counter,
            [{'medicine_id': 1, 'qty': 10, 'mode': 'unit'}], paid=30)
        with self.assertRaises(PosError) as cm:
            self.db.create_return(self.owner, sale['sale_id'],
                [{'medicine_id': 1, 'qty_units': 10},
                 {'medicine_id': 1, 'qty_units': 10}])
        self.assertEqual(str(cm.exception), 'return_qty_exceeds_sale')
        self.assertEqual(self.stock(1), 490)
        ret = self.db.create_return(self.owner, sale['sale_id'],
            [{'medicine_id': 1, 'qty_units': 4},
             {'medicine_id': 1, 'qty_units': 6}])
        self.assertEqual(ret['refund_total'], 30.0)
        self.assertEqual(self.stock(1), 500)

    def test_nan_infinity_bill_band(self):
        for kw in ({'discount_pct': float('nan'), 'paid': 30},
                   {'paid': float('inf')}, {'paid': float('nan')}):
            with self.assertRaises(PosError):
                self.db.create_sale(self.counter,
                    [{'medicine_id': 1, 'qty': 10, 'mode': 'unit'}], **kw)
        with self.assertRaises(PosError):
            self.db.create_sale(self.counter,
                [{'medicine_id': 1, 'qty': float('inf'), 'mode': 'unit'}],
                paid=30)
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM sales")['n'], 0)

    def test_garbage_expiry_receive_aur_sale_band(self):
        for bad in ('abc', '2026-99-99', '15-12-2026'):
            with self.assertRaises(PosError):
                self.db.receive_goods(1, 'BAD', bad, 10, 1)
        # Purani DB mein garbage batch ho to bhi kabhi na bike
        self.db.conn.execute(
            "INSERT INTO batches(medicine_id,batch_no,expiry_date,qty_units,"
            "cost_per_unit) VALUES(1,'GARBAGE','abc',50,1)")
        self.db.conn.commit()
        with self.assertRaises(PosError):
            self.db.create_sale(self.counter,
                [{'medicine_id': 1, 'qty': 520, 'mode': 'unit'}], paid=9999)

    def test_ghost_customer_udhaar_band(self):
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(self.counter,
                [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                paid=0, customer_id=99999)
        self.assertEqual(str(cm.exception), 'customer_not_found')
        with self.assertRaises(PosError):
            self.db.khata_entry('customer', 99999, 'debit', 500, 'ghost',
                                self.owner['id'])

    def test_zero_negative_price_bill_band(self):
        for brand, price, pack in (('DEMO Zero', 0, 10),
                                   ('DEMO Neg', -100, 10)):
            with self.assertRaises(PosError):
                self.db.add_medicine(brand=brand, generic='Z',
                    pack_units=pack, strip_units=10,
                    sale_price_pack=price, mrp_pack=price, demo=1) \
                    if price < 0 else self._zero_price_sale()
        with self.assertRaises(PosError):
            self.db.add_medicine(brand='DEMO Pack0', generic='Z',
                pack_units=0, strip_units=10, sale_price_pack=100,
                mrp_pack=100, demo=1)
    def _zero_price_sale(self):
        mid = self.db.add_medicine(brand='DEMO Zero', generic='Z',
            pack_units=10, strip_units=10, sale_price_pack=0,
            mrp_pack=0, demo=1)
        self.db.receive_goods(mid, 'Z1', exp(100), 100, 5)
        return self.db.create_sale(self.counter,
            [{'medicine_id': mid, 'qty': 10, 'mode': 'unit'}], paid=0)

    def test_duplicate_barcode_band_partial_scan_band(self):
        with self.assertRaises(PosError) as cm:
            self.db.add_medicine(brand='DEMO Dup', generic='X',
                barcode='DEMO-001', pack_units=10, strip_units=10,
                sale_price_pack=999, mrp_pack=999, demo=1)
        self.assertEqual(str(cm.exception), 'barcode_duplicate')
        self.assertIsNone(self.db.by_barcode('DEMO-00'))
        self.assertIsNone(self.db.by_barcode('%'))
        self.assertEqual(self.db.search_medicines('%'), [])
        self.assertEqual(self.db.search_medicines('_'), [])

    def test_receive_ghost_negative_band(self):
        with self.assertRaises(PosError):
            self.db.receive_goods(99999, 'G', exp(100), 10, 1)
        with self.assertRaises(PosError):
            self.db.receive_goods(1, 'G', exp(100), 10, 1, supplier_id=99999)
        with self.assertRaises(PosError):
            self.db.receive_goods(1, 'G', exp(100), 10, -5, supplier_id=1)
        with self.assertRaises(PosError):
            self.db.receive_goods(1, 'G', exp(100), 10, 1, supplier_id=1,
                                  other_cost=-1000)

    def test_licence_settings_tamper_bill_nahi_kholta(self):
        self.db.set_setting('licence_trial_started_at',
                            (date.today() - timedelta(days=200)).isoformat())
        self.db.set_setting('licence_last_seen_at', date.today().isoformat())
        self.db.set_setting('licence_plan', 'lifetime')  # haath se tamper
        st = self.db.licence_status()
        self.assertTrue(st['licence_tamper'])
        self.assertFalse(st['can_sell'])
        with self.assertRaises(PosError):
            self.db.create_sale(self.counter,
                [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=30)
        # Data phir bhi khula
        self.assertTrue(self.db.dashboard())
        self.assertTrue(self.db.export_csv_zip(self.owner['id']))

    def test_crafted_aur_trigger_backup_restore_band(self):
        crafted = os.path.join(self.tmp.name, 'crafted.db')
        c = sqlite3.connect(crafted)
        for t in ('staff', 'medicines', 'sales', 'batches'):
            c.execute(f'CREATE TABLE {t}(x TEXT)')
        c.commit(); c.close()
        self.assertFalse(self.db.verify_backup(crafted)['ok'])
        with self.assertRaises(PosError):
            self.db.restore_backup(crafted, self.owner['id'])
        self.assertEqual(self.stock(1), 500)  # kuch nahi badla
        good = self.db.backup(os.path.join(self.tmp.name, 'bk'),
                              self.owner['id'])
        evil = os.path.join(self.tmp.name, 'evil.db')
        import shutil; shutil.copyfile(good, evil)
        c = sqlite3.connect(evil)
        c.execute("CREATE TRIGGER evil AFTER INSERT ON sales BEGIN "
                  "UPDATE batches SET qty_units=999999; END")
        c.commit(); c.close()
        self.assertFalse(self.db.verify_backup(evil)['ok'])
        with self.assertRaises(PosError):
            self.db.restore_backup(evil, self.owner['id'])
        self.assertEqual(self.stock(1), 500)

    def test_pin_lock_barhta_hai(self):
        sid = self.db.add_staff('DEMO Brute', '7777', 'counter')
        for _ in range(4):
            self.assertIsNone(self.db.login(sid, '0000'))
        with self.assertRaises(PosError):
            self.db.login(sid, '0000')
        row = self.db.one("SELECT failed_attempts,locked_until FROM staff "
                          "WHERE id=?", (sid,))
        self.assertEqual(row['failed_attempts'], 5)  # reset nahi
        # Lock khatam farz karo, agli ghalti par lock dugna (10 min)
        self.db.conn.execute(
            "UPDATE staff SET locked_until='' WHERE id=?", (sid,))
        self.db.conn.commit()
        with self.assertRaises(PosError):
            self.db.login(sid, '0000')
        row = self.db.one("SELECT failed_attempts,locked_until FROM staff "
                          "WHERE id=?", (sid,))
        self.assertEqual(row['failed_attempts'], 6)
        from datetime import datetime
        mins = (datetime.fromisoformat(row['locked_until'])
                - datetime.now()).total_seconds() / 60
        self.assertGreater(mins, 9)

    def test_held_bill_doosre_counter_se_band(self):
        held = self.db.hold_bill(self.owner,
            {'cart': [{'medicine_id': 1, 'qty': 1}]}, 'owner-bill')
        with self.assertRaises(PosError):
            self.db.delete_held(held['held_id'], self.counter['id'],
                                actor=self.counter)
        with self.assertRaises(PosError):
            self.db.resume_held(held['held_id'], self.counter['id'],
                                actor=self.counter)
        self.assertTrue(self.db.delete_held(
            held['held_id'], self.owner['id'], actor=self.owner)['ok'])

    def test_export_csv_zip_pin_hash_nahi(self):
        self.db.create_sale(self.counter,
            [{'medicine_id': 1, 'qty': 10, 'mode': 'unit'}], paid=30)
        raw = self.db.export_csv_zip(self.owner['id'])
        z = zipfile.ZipFile(io.BytesIO(raw))
        self.assertIn('sales.csv', z.namelist())
        self.assertIn('khata.csv', z.namelist())
        blob = b''.join(z.read(n) for n in z.namelist())
        self.assertNotIn(b'pbkdf2', blob)
        self.assertNotIn(b'pin_hash', blob)

    def test_clock_peeche_expired_sale_band(self):
        # last_seen aaj hai; batch kal expire ho chuka — tareekh peeche
        # karne ki soorat mein bhi effective tareekh aaj hi rahegi.
        self.db.licence_status()
        mid = self.db.add_medicine(brand='DEMO Clock', generic='C',
            barcode='CLK1', pack_units=10, strip_units=10,
            sale_price_pack=100, mrp_pack=100, demo=1)
        self.db.receive_goods(mid, 'CLK-B', exp(-1), 50, 1)
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(self.counter,
                [{'medicine_id': mid, 'qty': 1, 'mode': 'unit'}], paid=100)
        self.assertEqual(str(cm.exception), 'expired_only')

if __name__ == '__main__':
    unittest.main()
