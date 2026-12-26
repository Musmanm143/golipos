"""B Modern Cloud redesign: paisay bug, hold, return, reprint, bill format."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import (PharmacyDB, PosError, seed_demo, receipt_text, whatsapp_text,
                  return_receipt_text)


class BModernCloudTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.counter = self.db.login(2, '2222')

    def tearDown(self):
        self.tmp.cleanup()

    # ---- QA paisay bug ----
    def test_udhaar_baghair_customer_bill_band(self):
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(self.counter,
                                [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=1)
        self.assertEqual(str(cm.exception), 'udhaar_customer_required')
        # bill bana hi nahi, stock bhi nahi kata
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM sales")['n'], 0)
        stock = self.db.one("SELECT SUM(qty_units) s FROM batches WHERE medicine_id=1")['s']
        self.assertEqual(stock, 500)

    def test_udhaar_customer_ke_saath_chalta_hai(self):
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                   paid=100, customer_id=1)
        self.assertEqual(sale['balance'], 200.0)
        self.assertEqual(sale['change'], 0.0)
        self.assertEqual(self.db.khata_balance('customer', 1), 200.0)

    def test_zyada_paid_change_wazeh_due_negative_nahi(self):
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=100)
        self.assertEqual(sale['due'], 0.0)
        self.assertEqual(sale['balance'], 0.0)
        self.assertEqual(sale['change'], 70.0)
        for width in (48, 32):
            txt = receipt_text(sale, width=width)
            self.assertIn('Change', txt)
            self.assertRegex(txt, r'Change\s+70\.00')
            self.assertRegex(txt, r'Balance\s+0\.00')
            self.assertNotIn('-70', txt)
        wa = whatsapp_text(sale)
        self.assertIn('Change: Rs 70.00', wa)
        self.assertIn('Balance: Rs 0.00', wa)

    def test_day_cash_change_nahi_ginta(self):
        self.db.create_sale(self.counter,
                            [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=100)
        dc = self.db.day_cash()
        self.assertEqual(dc['sales_total'], 30.0)
        self.assertEqual(dc['cash_received'], 30.0)   # 100 nahi
        self.assertEqual(dc['change_given'], 70.0)

    # ---- hold / multi-tab ----
    def test_hold_resume_delete(self):
        payload = {'cart': [{'id': 1, 'brand': 'DEMO Dawa A 500mg', 'qty': 10,
                             'mode': 'unit'}],
                   'disc': 0, 'paid': '', 'cust': '', 'total_estimate': 30}
        held = self.db.hold_bill(self.counter, payload, label='Walk-in')
        rows = self.db.list_held()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['items_count'], 1)
        # hold se stock nahi kata, sale nahi bani
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM sales")['n'], 0)
        resumed = self.db.resume_held(held['held_id'], self.counter['id'])
        self.assertEqual(resumed['payload']['cart'][0]['qty'], 10)
        self.assertEqual(self.db.list_held(), [])
        with self.assertRaises(PosError):
            self.db.resume_held(held['held_id'])
        held2 = self.db.hold_bill(self.counter, payload)
        self.db.delete_held(held2['held_id'])
        self.assertEqual(self.db.list_held(), [])
        with self.assertRaises(PosError):
            self.db.hold_bill(self.counter, {'cart': []})

    # ---- sales return ----
    def test_return_stock_wapas_cash_refund(self):
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 20, 'mode': 'unit'}], paid=60)
        before = self.db.one(
            "SELECT SUM(qty_units) s FROM batches WHERE medicine_id=1")['s']
        ret = self.db.create_return(self.owner, sale['sale_id'],
                                    [{'medicine_id': 1, 'qty_units': 10}],
                                    reason='TEST wapsi')
        self.assertEqual(ret['refund_total'], 30.0)
        self.assertEqual(ret['cash_refund'], 30.0)
        self.assertEqual(ret['khata_credit'], 0.0)
        after = self.db.one(
            "SELECT SUM(qty_units) s FROM batches WHERE medicine_id=1")['s']
        self.assertEqual(after, before + 10)
        self.assertIn('SALE RETURN', return_receipt_text(ret))
        # day cash refund minus
        self.assertEqual(self.db.day_cash()['cash_received'], 30.0)
        # sold se zyada wapsi band (20 biki, 10 wapas, ab 11 aur nahi)
        with self.assertRaises(PosError) as cm:
            self.db.create_return(self.owner, sale['sale_id'],
                                  [{'medicine_id': 1, 'qty_units': 11}])
        self.assertEqual(str(cm.exception), 'return_qty_exceeds_sale')

    def test_return_udhaar_bill_khata_kam(self):
        sale = self.db.create_sale(self.owner,
                                   [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                   paid=100, customer_id=1)  # total 300, udhaar 200
        ret = self.db.create_return(self.owner, sale['sale_id'],
                                    [{'medicine_id': 1, 'qty_units': 50}])
        self.assertEqual(ret['refund_total'], 150.0)
        self.assertEqual(ret['khata_credit'], 150.0)
        self.assertEqual(ret['cash_refund'], 0.0)
        self.assertEqual(self.db.khata_balance('customer', 1), 50.0)

    def test_return_discount_wali_qeemat(self):
        sale = self.db.create_sale(self.owner,
                                   [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                   discount_pct=10, paid=270)
        ret = self.db.create_return(self.owner, sale['sale_id'],
                                    [{'medicine_id': 1, 'qty_units': 10}])
        self.assertEqual(ret['refund_total'], 27.0)  # 30 - 10% discount

    # ---- purana bill search / reprint ----
    def test_purana_bill_search_reprint(self):
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}],
                                   paid=100, customer_id=1)
        rows = self.db.search_sales(str(sale['sale_id']))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['customer_name'], 'DEMO Customer')
        self.assertEqual(len(self.db.search_sales('DEMO Customer')), 1)
        again = self.db.get_sale(sale['sale_id'])
        self.assertEqual(again['total'], 30.0)
        self.assertEqual(again['change'], 70.0)
        self.assertEqual(again['items'][0]['returnable_units'], 10)
        txt = receipt_text(again, width=48)
        self.assertIn(f"Invoice No: {sale['sale_id']}", txt)
        self.assertIn('DEMO Customer', txt)
        self.assertIsNone(self.db.get_sale(99999))

    # ---- market bill format ----
    def test_bill_format_header_columns_footer(self):
        self.db.save_shop_settings(name='TEST Medical Store', address='TEST Road, Jhang',
                                   phone='0300-1234567', licence='LIC-TEST-1',
                                   return_policy='Wapsi 7 din bill ke saath')
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 10, 'mode': 'unit'}],
                                   paid=50, customer_id=1)
        for width in (48, 32):
            txt = receipt_text(sale, width=width)
            self.assertTrue(all(len(l) <= width or 'easyraho.com' in l for l in txt.splitlines()), txt)
            self.assertIn('TEST Medical Store', txt)
            self.assertIn('TEST Road, Jhang', txt)
            self.assertIn('0300-1234567', txt)
            self.assertIn('Licence No: LIC-TEST-1', txt)
            self.assertRegex(txt, r'Sr\s+Item\s+Qty\s+Rate\s+Amount')
            self.assertIn('Invoice No:', txt)
            self.assertIn('Customer', txt)
            self.assertIn('Cashier', txt)
            self.assertIn('Sub Total', txt)
            self.assertIn('NET TOTAL', txt)
            self.assertRegex(txt, r'Paid\s+50\.00')
            self.assertRegex(txt, r'Balance\s+0\.00')
            self.assertRegex(txt, r'Change\s+20\.00')
            self.assertIn('Shukriya', txt)
            self.assertIn('Wapsi 7 din', txt)
            self.assertNotIn('DEMO-B1', txt)   # batch number bill par NAHI
            self.assertNotIn('Batch', txt)
        # qty goliyan, rate ek goli
        self.assertRegex(receipt_text(sale, width=48),
                         r'DEMO Dawa A 500mg\s+10\s+3\s+30')

    def test_dashboard_kpi(self):
        self.db.create_sale(self.counter,
                            [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=30)
        d = self.db.dashboard()
        self.assertEqual(d['today']['sales_total'], 30.0)
        self.assertIn('today_profit', d)
        self.assertIn('near_expiry_count', d)
        self.assertGreaterEqual(d['near_expiry_count'], 1)  # DEMO batch 25 din


if __name__ == '__main__':
    unittest.main()
