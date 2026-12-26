"""Upgrade 2026-12-15 hissa 2: loyalty points, supplier payment schedule,
staff attendance, roz cash milan farq, expiry discount tajweez,
top sellers + mahina munafa chart, bill QR dukaan maloomat, Urdu awaz.
B Modern + Urdu/English + RBAC + bill credit line barqarar."""
import os, sys, tempfile, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, PosError, seed_demo, receipt_text

APP = open(os.path.join(os.path.dirname(__file__), '..', 'app.py'),
           encoding='utf-8').read()
TODAY = date.today()


def days_ahead(n):
    return (TODAY + timedelta(days=n)).isoformat()


class Upgrade2Test(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.sup = self.db.one(
            "SELECT id FROM suppliers ORDER BY id LIMIT 1")['id']
        self.cust = self.db.add_party('customer', 'Ahmed Raza',
                                      '0300-1234567')

    def tearDown(self):
        self.tmp.cleanup()

    def med(self, brand, stock, cost=2.0, price=300, pack=100,
            expiry_days=300):
        mid = self.db.add_medicine(
            brand=brand, generic='Test Generic', company='Test Co',
            pack_units=pack, strip_units=10, unit_name='tablet',
            mrp_pack=price, sale_price_pack=price)
        self.db.receive_goods(mid, f'B-{mid}', days_ahead(expiry_days),
                              stock, cost, self.sup)
        return mid

    def sell(self, mid, qty, customer=None, paid=100000):
        return self.db.create_sale(
            self.owner, [{'medicine_id': mid, 'qty': qty, 'mode': 'unit'}],
            paid=paid, customer_id=customer)

    # 1. Loyalty ---------------------------------------------------------
    def test_loyalty_points_bill_se_bante_hain(self):
        mid = self.med('Loyalty Dawa', 500, price=1000)  # Rs 10/goli
        self.sell(mid, 150, customer=self.cust)          # Rs 1500 -> 15 pts
        self.sell(mid, 50)                               # customer nahi
        bal = self.db.loyalty_balance(self.cust)
        self.assertEqual((bal['earned'], bal['balance']), (15, 15))
        self.assertEqual(bal['value_rs'], 15.0)
        lst = self.db.loyalty_list()
        row = [r for r in lst['customers'] if r['id'] == self.cust][0]
        self.assertEqual(row['balance'], 15)
        self.assertIn('khata_balance', row)

    def test_loyalty_redeem_khata_credit_aur_hadd(self):
        self.db.set_setting('loyalty_min_redeem', '10')
        self.db.conn.commit()
        mid = self.med('Redeem Dawa', 500, price=1000)
        self.sell(mid, 200, customer=self.cust, paid=0)  # Rs 2000 udhaar, 20 pts
        with self.assertRaises(PosError):                # min se kam
            self.db.loyalty_redeem(self.cust, 5, staff_id=1)
        with self.assertRaises(PosError):                # balance se zyada
            self.db.loyalty_redeem(self.cust, 25, staff_id=1)
        r = self.db.loyalty_redeem(self.cust, 20, staff_id=1)
        self.assertEqual((r['value_rs'], r['balance_after']), (20.0, 0))
        self.assertEqual(r['khata_balance'], 1980.0)     # 2000 - 20 credit
        # band ho to redeem rukta hai
        self.db.set_setting('loyalty_enabled', '0')
        self.db.conn.commit()
        with self.assertRaises(PosError):
            self.db.loyalty_redeem(self.cust, 10, staff_id=1)

    def test_loyalty_return_par_points_wapas(self):
        mid = self.med('Return Dawa', 500, price=1000)
        sale = self.sell(mid, 100, customer=self.cust)   # Rs 1000 -> 10 pts
        self.db.create_return(self.owner, sale['sale_id'],
                              [{'medicine_id': mid, 'qty_units': 50}],
                              reason='test')
        bal = self.db.loyalty_balance(self.cust)
        self.assertEqual((bal['earned'], bal['returned_points'],
                          bal['balance']), (10, 5, 5))

    # 2. Supplier schedule ----------------------------------------------
    def test_supplier_schedule_bucket_aur_total(self):
        self.db.supplier_schedule_add(self.sup, days_ahead(-3), 5000,
                                      'purana bill', staff_id=1)
        self.db.supplier_schedule_add(self.sup, days_ahead(0), 2000,
                                      '', staff_id=1)
        self.db.supplier_schedule_add(self.sup, days_ahead(5), 3000,
                                      '', staff_id=1)
        self.db.supplier_schedule_add(self.sup, days_ahead(40), 9000,
                                      '', staff_id=1)
        d = self.db.supplier_schedule_list()
        buckets = [r['bucket'] for r in d['rows']]
        self.assertEqual(buckets, ['overdue', 'today', 'week', 'later'])
        self.assertEqual(d['pending_total'], 19000.0)
        self.assertEqual(d['overdue_total'], 5000.0)
        self.assertEqual(d['due_week_total'], 10000.0)

    def test_supplier_schedule_pay_khata_aur_double_pay_rok(self):
        before = self.db.khata_balance('supplier', self.sup)
        sid = self.db.supplier_schedule_add(
            self.sup, days_ahead(2), 4000, '', staff_id=1)['id']
        r = self.db.supplier_schedule_pay(sid, record_khata=True,
                                          staff_id=1)
        self.assertEqual(r['supplier_balance'], before - 4000)
        with self.assertRaises(PosError):                # dobara pay band
            self.db.supplier_schedule_pay(sid, staff_id=1)
        with self.assertRaises(PosError):                # paid delete band
            self.db.supplier_schedule_delete(sid, staff_id=1)
        sid2 = self.db.supplier_schedule_add(
            self.sup, days_ahead(9), 1000, '', staff_id=1)['id']
        self.assertTrue(self.db.supplier_schedule_delete(sid2)['ok'])
        with self.assertRaises(PosError):
            self.db.supplier_schedule_add(99999, days_ahead(1), 100)
        with self.assertRaises(PosError):
            self.db.supplier_schedule_add(self.sup, 'ghalat', 100)

    # 3. Attendance ------------------------------------------------------
    def test_attendance_mark_summary_upsert(self):
        self.db.attendance_mark(1, TODAY.isoformat(), 'present',
                                in_time='09:00', marked_by=1)
        self.db.attendance_mark(1, TODAY.isoformat(), 'half', marked_by=1)
        d = self.db.attendance_list(TODAY.isoformat()[:7])
        row = [s for s in d['summary'] if s['id'] == 1][0]
        self.assertEqual((row['present'], row['half'], row['marked_days']),
                         (0, 1, 1))
        self.assertEqual(len(d['entries']), 1)           # upsert, duplicate nahi

    def test_attendance_future_aur_ghalat_status_rok(self):
        with self.assertRaises(PosError):
            self.db.attendance_mark(1, days_ahead(1), 'present')
        with self.assertRaises(PosError):
            self.db.attendance_mark(1, TODAY.isoformat(), 'soya-hua')
        with self.assertRaises(PosError):
            self.db.attendance_mark(99999, TODAY.isoformat(), 'present')

    # 4. Cash milan ------------------------------------------------------
    def test_cash_count_farq_hisaab(self):
        mid = self.med('Cash Dawa', 500, price=1000)     # Rs 10/goli
        self.sell(mid, 100, paid=1000)                   # cash 1000
        preview = self.db.cash_count_preview()
        self.assertEqual(preview['cash_expected'], 1000.0)
        r = self.db.cash_count_save(counted_cash=950, opening_cash=500,
                                    note='farq test', staff_id=1)
        # expected = 500 opening + 1000 = 1500, counted 950 -> farq -550
        self.assertEqual((r['expected_cash'], r['variance'], r['status']),
                         (1500.0, -550.0, 'kam'))
        lst = self.db.cash_count_list()
        self.assertEqual(lst['total_variance'], -550.0)
        self.assertEqual(lst['farq_wale_din'], 1)

    def test_cash_count_denominations_se_jama(self):
        r = self.db.cash_count_save(
            denominations={'1000': 2, '500': 1, '100': 3, '50': 1},
            staff_id=1)
        self.assertEqual(r['counted_cash'], 2850.0)
        with self.assertRaises(PosError):
            self.db.cash_count_save(counted_cash=None)

    # 5. Expiry discount tajweez ----------------------------------------
    def test_expiry_discount_tier_aur_cost_hadd(self):
        # 20 din baqi, qeemat Rs 10/goli, cost Rs 2 -> 20% tier (slow +5=25)
        self.med('Qareeb Expiry', 100, cost=2.0, price=1000, expiry_days=20)
        # cost qeemat ke qareeb: Rs 9.9 cost, Rs 10 qeemat -> gunjaish nahi
        self.med('Mehngi Cost', 100, cost=9.9, price=1000, expiry_days=20)
        # 80 din baqi -> 5%
        self.med('Door Expiry', 100, cost=2.0, price=1000, expiry_days=80)
        # expire shuda list mein nahi aata
        self.med('Expire Shuda', 100, cost=2.0, price=1000, expiry_days=-1)
        d = self.db.expiry_discount_suggestions(within_days=90)
        by_brand = {r['brand']: r for r in d['rows']}
        self.assertNotIn('Expire Shuda', by_brand)
        self.assertEqual(by_brand['Qareeb Expiry']['suggested_pct'], 25)
        self.assertEqual(by_brand['Qareeb Expiry']['action'],
                         'discount_jaldi')
        self.assertEqual(by_brand['Mehngi Cost']['suggested_pct'], 0)
        self.assertEqual(by_brand['Mehngi Cost']['action'], 'claim')
        self.assertEqual(by_brand['Door Expiry']['suggested_pct'], 5)
        # tajweez qeemat laagat se neeche kabhi nahi
        for r in d['rows']:
            if r['suggested_pct']:
                self.assertGreaterEqual(r['suggested_unit_price'],
                                        r['cost_per_unit'])

    # 6. Charts ----------------------------------------------------------
    def test_charts_top_sellers_aur_mahina_munafa(self):
        mid = self.med('Chart Dawa', 1000, cost=2.0, price=1000)
        mid2 = self.med('Kam Bikne Wali', 1000, cost=2.0, price=1000)
        self.sell(mid, 100)                              # Rs 1000, cost 200
        self.sell(mid2, 10)
        d = self.db.charts_data(months=12, top_days=30)
        self.assertEqual(d['top_sellers'][0]['brand'], 'Chart Dawa')
        self.assertEqual(d['top_sellers'][0]['qty'], 100)
        self.assertEqual(len(d['monthly_profit']), 12)
        cur = d['monthly_profit'][-1]
        self.assertEqual(cur['month'], TODAY.isoformat()[:7])
        self.assertEqual((cur['sales'], cur['profit']), (1100.0, 880.0))
        self.assertEqual(d['monthly_profit'][0]['profit'], 0)

    # 7. Bill QR ---------------------------------------------------------
    def test_bill_qr_dukaan_maloomat(self):
        self.db.save_shop_settings(name='Test Medical Store',
                                   address='Main Road Jhang',
                                   phone='0300-1234567', licence='LIC-1',
                                   staff_id=1)
        payload = self.db.shop_qr_payload()
        self.assertIn('Test Medical Store', payload)
        self.assertIn('0300-1234567', payload)
        svg = self.db.shop_qr_svg()
        self.assertTrue(svg.startswith('<svg'))
        self.db.set_setting('bill_qr_enabled', '0')
        self.db.conn.commit()
        self.assertEqual(self.db.shop_qr_svg(), '')

    def test_bill_credit_line_single_line_barqarar(self):
        mid = self.med('Credit Dawa', 100, price=1000)
        sale = self.sell(mid, 10)
        for width in (32, 48, 80):
            text = receipt_text(sale, width=width)
            self.assertIn('GoliPOS', text)

    # 8. Settings + UI wiring -------------------------------------------
    def test_settings_voice_loyalty_qr_save(self):
        s = self.db.save_pos_settings(
            {'voice_enabled': False, 'loyalty_enabled': True,
             'loyalty_rs_per_point': 50, 'loyalty_point_value_rs': 2,
             'loyalty_min_redeem': 25, 'bill_qr_enabled': False},
            staff_id=1, actor_role='owner')
        self.assertFalse(s['voice_enabled'])
        self.assertEqual(s['loyalty_rs_per_point'], 50.0)
        self.assertEqual(self.db.loyalty_config()['min_redeem'], 25)
        pub = self.db.public_settings()
        self.assertIn('voice_enabled', pub)
        with self.assertRaises(PosError):
            self.db.save_pos_settings({'loyalty_rs_per_point': 0},
                                      staff_id=1, actor_role='owner')

    def test_ui_screens_awaz_qr_rbac_wiring(self):
        for screen in ('loyalty', 'suppliersched', 'attendance',
                       'cashcount', 'expirydiscount', 'charts'):
            self.assertIn(f"VIEWS.{screen}", APP)
            self.assertIn(f"'{screen}'", APP)
        self.assertIn('speechSynthesis', APP)
        self.assertIn('speakUrdu', APP)
        self.assertIn('st_voice_enabled', APP)           # Settings band option
        self.assertIn('shop_qr_svg', APP)
        for route in ('/api/loyalty', '/api/supplier-schedule',
                      '/api/attendance', '/api/cash-count',
                      '/api/expiry-discount', '/api/charts',
                      '/api/loyalty-redeem'):
            self.assertIn(route, APP)
        # RBAC: naye routes pharmacist+ hain, counter nahi
        self.assertIn("'/api/loyalty': PHARM", APP)
        self.assertIn("'/api/cash-count': PHARM", APP)
        self.assertIn("'/api/attendance': PHARM", APP)


if __name__ == '__main__':
    unittest.main()
