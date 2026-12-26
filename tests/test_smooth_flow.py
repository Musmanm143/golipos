"""Smooth working flow (2026-12-15): keyboard bill contract, focus wapas,
hold/resume, change, udhaar rok, discount rakam (Rs -> % hisaab),
search ranking (zyada bikne wali upar), sound setting.

UI keyboard flow asal browser mein Playwright se verify hua (report dekhein);
yahan wohi contract HTML/JS mein bandha hai taake dobara na toote, aur
andar ka hisaab core par naapa hai.
"""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import PharmacyDB, PosError, seed_demo

APP = open(os.path.join(os.path.dirname(__file__), '..', 'app.py'),
           encoding='utf-8').read()


class SmoothFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.counter = self.db.login(2, '2222')  # discount limit 5%

    def tearDown(self):
        self.tmp.cleanup()

    # ---- keyboard bill contract (HTML/JS) ----
    def test_f1_madad_f2_payment_f3_search(self):
        self.assertIn("e.key==='F1'", APP)
        self.assertIn('toggleHelp', APP)
        self.assertIn('helpOverlay', APP)
        # F2 payment (paid cursor), F3 search cursor
        self.assertIn("e.key==='F2'", APP)
        self.assertIn("document.querySelector('#paid')", APP)
        self.assertIn("e.key==='F3'", APP)

    def test_qty_step_aur_focus_wapas(self):
        # Enter par dawaai shamil, cursor qty mein; qty Enter par search wapas
        self.assertIn("data-qtyin", APP)
        self.assertIn("inp.focus();inp.select()", APP)
        self.assertIn("refreshLine(i);$('#q').focus()", APP)
        # qty mein s/p/u mode ek key, Delete line, Ctrl+Delete aakhri line
        self.assertIn("'strip'", APP)
        self.assertIn("e.key==='Delete'", APP)
        self.assertIn("e.key==='Delete'&&e.ctrlKey", APP)

    def test_hold_resume_cancel_keys(self):
        for key in ('F7', 'F8', 'F9', 'F10'):
            self.assertIn(f"e.key==='{key}'", APP)
        self.assertIn('cancelBtn', APP)
        # refresh par tokri mehfooz
        self.assertIn('pos_cart_v1', APP)

    def test_search_debounce_aur_pehla_highlight(self):
        self.assertIn('setTimeout(search,80)', APP)
        self.assertIn('firstEnabled', APP)

    def test_discount_rakam_field_aur_limit_error_foran(self):
        self.assertIn('id="discRs"', APP)
        self.assertIn("discMode='rs'", APP)
        self.assertIn('saleWarn', APP)
        self.assertIn('overLimit', APP)

    def test_aawaz_setting(self):
        self.assertIn('st_sound_enabled', APP)
        self.assertIn('function beep', APP)
        s = self.db.pos_settings()
        self.assertTrue(s['sound_enabled'])  # default ON
        self.assertIn('sound_enabled', self.db.public_settings())
        saved = self.db.save_pos_settings({'sound_enabled': False},
                                          staff_id=1, actor_role='owner')
        self.assertFalse(saved['sound_enabled'])

    def test_counter_login_seedha_sale(self):
        self.assertIn("ME.role==='counter'?'sale':'dashboard'", APP)

    def test_total_hamesha_nazar_counter_scroll_nahi(self):
        self.assertIn('.bill-card{height:100%', APP)
        self.assertIn('#cart{overflow:auto', APP)
        self.assertIn('.counter-wrap{height:calc(100vh', APP)

    # ---- hisaab: discount rakam -> % (core hisaab nahi badla) ----
    def test_discount_rakam_hisaab(self):
        # 3 dawaai: 30 + 250 + 30 = 310, discount Rs 15
        # UI pct = 15/310*100 bhejti hai, core discount_amount = 15.00
        pct = 15 / 310 * 100
        sale = self.db.create_sale(
            self.counter,
            [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'},
             {'medicine_id': 2, 'qty': 1, 'mode': 'unit'},
             {'medicine_id': 1, 'qty': 1, 'mode': 'strip'}],
            discount_pct=pct, paid=500)
        self.assertEqual(sale['subtotal'], 310.0)
        self.assertEqual(sale['discount_amount'], 15.0)
        self.assertEqual(sale['total'], 295.0)
        self.assertEqual(sale['change'], 205.0)

    def test_discount_limit_rakam_mein_bhi_rokti_hai(self):
        # counter limit 5%: Rs 10 discount 30 par = 33% -> band
        # (UI rakam ko subtotal par cap karti hai, pct kabhi 100 se upar nahi)
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(
                self.counter,
                [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}],
                discount_pct=10 / 30 * 100, paid=100)
        self.assertEqual(str(cm.exception), 'discount_limit')

    def test_change_hisaab(self):
        sale = self.db.create_sale(
            self.counter, [{'medicine_id': 1, 'qty': 2, 'mode': 'strip'}],
            paid=100)
        self.assertEqual(sale['total'], 60.0)
        self.assertEqual(sale['change'], 40.0)
        self.assertEqual(sale['balance'], 0.0)

    def test_udhaar_rok(self):
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(
                self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}],
                paid=10)
        self.assertEqual(str(cm.exception), 'udhaar_customer_required')

    def test_hold_resume_cart_mehfooz(self):
        payload = {'cart': [{'id': 1, 'qty': 2, 'mode': 'strip'}],
                   'disc': 0, 'discRs': 0, 'discMode': 'pct', 'paid': '10',
                   'cust': '', 'total_estimate': 60}
        held = self.db.hold_bill(self.counter, payload, label='')
        listed = self.db.list_held()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['items_count'], 1)
        resumed = self.db.resume_held(held['held_id'], self.counter['id'])
        self.assertEqual(resumed['payload']['cart'][0]['qty'], 2)
        self.assertEqual(resumed['payload']['paid'], '10')
        self.assertEqual(self.db.list_held(), [])

    def test_search_zyada_bikne_wali_upar(self):
        # Dawa B zyada bikti hai, to khali search mein Dawa A (stock zyada)
        # se upar aani chahiye — pehla match counter ka hota hai
        for _ in range(3):
            self.db.create_sale(self.owner,
                                [{'medicine_id': 2, 'qty': 1, 'mode': 'unit'}],
                                paid=250)
        rows = self.db.search_medicines('DEMO Dawa')
        brands = [r['brand'] for r in rows]
        self.assertLess(brands.index('DEMO Dawa B Syrup'),
                        brands.index('DEMO Dawa A 500mg'))
        self.assertEqual(rows[0]['sold_units'], 3)

    def test_khali_search_stock_wali_upar(self):
        # Counter khulte hi khali search: stock wali dawaai pehle,
        # khali-barcode catalogue dawaaiyan upar nahi aani chahiyein
        rows = self.db.search_medicines('')
        self.assertGreater(rows[0]['stock_units'], 0)

    def test_search_barcode_exact_sab_se_upar(self):
        rows = self.db.search_medicines('DEMO-002')
        self.assertEqual(rows[0]['brand'], 'DEMO Dawa B Syrup')


if __name__ == '__main__':
    unittest.main()
