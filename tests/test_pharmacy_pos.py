import os, sys, tempfile, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, PosError, seed_demo, receipt_text, whatsapp_text, normalize_digits

def exp(days): return (date.today() + timedelta(days=days)).isoformat()

class PosTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.counter = self.db.login(2, '2222')
    def tearDown(self): self.tmp.cleanup()

    def test_01_demo_labelled(self):
        meds = self.db.stock_list()
        self.assertTrue(meds and all(m['brand'].startswith('DEMO') for m in meds))
    def test_02_pin_wrong_rejected(self):
        self.assertIsNone(self.db.login(1, '9999'))
    def test_03_pin_correct(self):
        self.assertEqual(self.owner['role'], 'owner')
    def test_04_search_brand_and_generic(self):
        self.assertTrue(self.db.search_medicines('Dawa A'))
        self.assertTrue(self.db.search_medicines('Generic B'))
    def test_05_barcode_exact(self):
        self.assertEqual(self.db.by_barcode('DEMO-001')['brand'], 'DEMO Dawa A 500mg')
    def test_06_pack_strip_unit_conversion(self):
        med = self.db.by_barcode('DEMO-001')
        self.assertEqual(self.db.units_for(med, 1, 'pack'), 100)
        self.assertEqual(self.db.units_for(med, 2, 'strip'), 20)
        self.assertEqual(self.db.units_for(med, 7, 'unit'), 7)
    def test_07_fefo_earliest_expiry_first(self):
        sale = self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=30)
        self.assertEqual(sale['items'][0]['batches'][0]['batch_no'], 'DEMO-B1')
    def test_08_expired_sale_blocked(self):
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(self.counter, [{'medicine_id': 4, 'qty': 1, 'mode': 'strip'}], paid=100)
        self.assertEqual(str(cm.exception), 'expired_only')
    def test_09_discount_over_staff_limit_blocked(self):
        with self.assertRaises(PosError):
            self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}],
                                discount_pct=10, paid=30)
    def test_10_discount_within_limit(self):
        sale = self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                   discount_pct=5, paid=285)
        self.assertEqual(sale['total'], 285.0)
    def test_11_rx_required_blocked_without_doctor(self):
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(self.owner, [{'medicine_id': 3, 'qty': 1, 'mode': 'strip'}], paid=200)
        self.assertEqual(str(cm.exception), 'prescription_required')
    def test_12_controlled_register_entry(self):
        self.db.create_sale(self.owner, [{'medicine_id': 3, 'qty': 1, 'mode': 'strip'}], paid=200,
                            patient_name='DEMO Patient', doctor_name='DEMO Doctor')
        reg = self.db.controlled_register()
        self.assertEqual(len(reg), 1)
        self.assertEqual(reg[0]['patient_name'], 'DEMO Patient')
        self.assertEqual(len(self.db.prescriptions()), 1)
    def test_13_expiry_buckets_90_60_30_expired(self):
        a = self.db.expiry_alerts()
        self.assertEqual(len(a['expired']), 1); self.assertEqual(len(a['d30']), 1)
        self.assertEqual(len(a['d60']), 1); self.assertEqual(len(a['d90']), 1)
    def test_14_low_stock_alert(self):
        names = [m['brand'] for m in self.db.low_stock()]
        self.assertIn('DEMO Dawa B Syrup', names)
    def test_15_goods_receive_adds_batch_and_supplier_khata(self):
        before = self.db.khata_balance('supplier', 1)
        self.db.receive_goods(2, 'DEMO-NEW', exp(300), 10, 180, supplier_id=1)
        self.assertEqual(self.db.khata_balance('supplier', 1), before + 1800)
        self.assertTrue(any(b['batch_no'] == 'DEMO-NEW' for b in self.db.batches(2)))
    def test_16_adjustment_requires_reason(self):
        with self.assertRaises(PosError):
            self.db.adjust_stock(1, -5, '')
        self.db.adjust_stock(1, -5, 'DEMO toota hua')
        self.assertEqual(self.db.one("SELECT qty_units FROM batches WHERE id=1")['qty_units'], 195)
    def test_17_customer_udhaar_and_payment(self):
        sale = self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                   paid=100, customer_id=1)
        self.assertEqual(sale['due'], 200.0)
        self.assertEqual(self.db.khata_balance('customer', 1), 200.0)
        self.db.khata_entry('customer', 1, 'credit', 200, 'Payment')
        self.assertEqual(self.db.khata_balance('customer', 1), 0.0)
    def test_18_report_profit_and_staff_sale(self):
        self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}], paid=300)
        r = self.db.report(exp(-1), exp(0))
        self.assertEqual(r['sales_total'], 300.0)
        self.assertEqual(r['profit'], 100.0)  # 100 units x cost 2 = 200
        self.assertEqual(r['staff_sale'][0]['total'], 300.0)
    def test_19_day_cash(self):
        self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=30)
        d = self.db.day_cash()
        self.assertEqual(d['sales_count'], 1); self.assertEqual(d['cash_received'], 30.0)
    def test_20_backup_copy_created(self):
        dest = self.db.backup(os.path.join(self.tmp.name, 'backups'))
        self.assertTrue(os.path.isfile(dest) and os.path.getsize(dest) > 0)
    def test_21_receipt_80mm_width_and_whatsapp(self):
        sale = self.db.create_sale(self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=30)
        txt = receipt_text(sale)
        self.assertTrue(all(len(l) <= 48 for l in txt.splitlines()))
        self.assertIn('TOTAL', txt)
        self.assertIn('Bill #', whatsapp_text(sale))
        self.assertNotIn('None', txt)
    def test_21b_whatsapp_discount_line_and_seed_unit(self):
        # Seed DEMO medicines ka unit_name khali nahi (receipt par None nahi)
        for row in self.db.q("SELECT unit_name FROM medicines WHERE demo=1"):
            self.assertTrue(row['unit_name'])
        sale = self.db.create_sale(self.owner, [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                   discount_pct=10, paid=270)
        msg = whatsapp_text(sale)
        self.assertIn('Sub Total: Rs 300.00', msg)
        self.assertIn('Discount 10%: -Rs 30.00', msg)
        self.assertIn('Net Total: Rs 270.00', msg)
    def test_22_urdu_digits_normalized(self):
        self.assertEqual(normalize_digits('۱۲۳'), '123')
    def test_23_insufficient_stock_blocked(self):
        with self.assertRaises(PosError):
            self.db.create_sale(self.owner, [{'medicine_id': 2, 'qty': 999, 'mode': 'unit'}], paid=1)
    def test_24_prescription_record_manual(self):
        rid = self.db.add_prescription('DEMO Patient', 'DEMO Doctor', notes='DEMO note')
        self.assertEqual(self.db.prescriptions()[0]['id'], rid)

if __name__ == '__main__':
    unittest.main(verbosity=2)
