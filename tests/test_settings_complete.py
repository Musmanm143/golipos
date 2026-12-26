"""Mukammal Settings: validation + har setting ka asal asar (bill, sale,
counter, expiry, low stock, backup, print, RBAC)."""
import base64, http.client, json, os, sys, tempfile, threading, unittest
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import (PharmacyDB, PosError, seed_demo, receipt_text, whatsapp_text,
                  escpos_bytes, print_receipt_escpos)

PNG_1PX = ('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwC'
           'AAAAC0lEQVR42mP8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=')


class SettingsCompleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.counter = self.db.login(2, '2222')

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, **kw):
        return self.db.save_pos_settings(kw, staff_id=1, actor_role='owner')

    # ---- defaults: kuch invent nahi, purana rawaiya ----
    def test_defaults_khali_aur_mehfooz(self):
        s = self.db.pos_settings()
        self.assertEqual(s['shop_name'], '')            # invent nahi
        self.assertEqual(self.db.shop_info()['name'], 'DEMO Medical Store')
        self.assertEqual(s['printer_size'], '80')
        self.assertFalse(s['auto_print'])
        self.assertEqual(s['print_copies'], 1)
        self.assertTrue(s['cash_drawer'])
        self.assertEqual(s['default_qty_mode'], 'strip')
        self.assertEqual(s['udhaar_limit'], 0)          # koi limit nahi
        self.assertTrue(s['price_verify_required'])     # default ON
        self.assertEqual(s['expiry_alert_days'], 30)
        self.assertEqual(s['low_stock_default'], 0)
        self.assertFalse(s['fbr']['tax_enabled'])
        self.assertEqual(s['fbr']['tax_pct'], 0)        # rate invent nahi
        self.assertFalse(s['auto_backup'])
        self.assertEqual(s['language'], 'ur')
        self.assertEqual(s['font_size'], 'normal')
        self.assertEqual(s['last_backup_at'], '')

    def test_save_roundtrip_tamam_sections(self):
        s = self.save(
            shop_name='TEST Medical', shop_name_ur='ٹیسٹ میڈیکل',
            shop_address='TEST Road', shop_phone='0300-1234567',
            shop_whatsapp='0300-7654321', shop_licence='LIC-1',
            shop_licence_category='8A', shop_pharmacist_name='TEST Pharmacist',
            shop_logo=PNG_1PX, return_policy='Wapsi 7 din',
            printer_size='58', auto_print=True, print_copies=2,
            cash_drawer=False, bill_language='ur', bill_show_generic=True,
            bill_show_footer=False, default_qty_mode='pack',
            udhaar_limit=5000, expiry_alert_days=60, low_stock_default=25,
            auto_backup=True, auto_backup_time='22:30',
            backup_folder='/tmp/test-backups', language='en',
            font_size='large',
            fbr={'enabled': True, 'mode': 'mock', 'ntn': '1234567-8',
                 'strn': '32-77-1234-001-01', 'pos_id': 'POS1',
                 'token': 'secret-token-9999', 'tax_enabled': True,
                 'tax_pct': ''})
        self.assertEqual(s['shop_name_ur'], 'ٹیسٹ میڈیکل')
        self.assertEqual(s['printer_size'], '58')
        self.assertEqual(s['print_copies'], 2)
        self.assertFalse(s['cash_drawer'])
        self.assertEqual(s['default_qty_mode'], 'pack')
        self.assertEqual(s['udhaar_limit'], 5000)
        self.assertEqual(s['fbr']['token_masked'], '****9999')
        self.assertNotIn('secret-token', json.dumps(s))  # asal token kabhi nahi
        self.assertEqual(s['fbr']['tax_pct'], 0)          # khali rate = 0
        self.assertEqual(s['language'], 'en')
        self.assertEqual(s['font_size'], 'large')
        # token khali chhodo to purana mehfooz
        s2 = self.save(fbr={'token': None})
        self.assertEqual(s2['fbr']['token_masked'], '****9999')

    def test_validation_ghalti_par_kuch_save_nahi(self):
        self.save(shop_name='TEST Medical')
        cases = [
            ({'shop_phone': 'abc'}, 'settings_phone_invalid'),
            ({'shop_phone': '123'}, 'settings_phone_invalid'),
            ({'shop_whatsapp': 'xyz'}, 'settings_whatsapp_invalid'),
            ({'shop_licence_category': '9Z'}, 'settings_licence_category_invalid'),
            ({'shop_logo': 'not-an-image'}, 'settings_logo_invalid'),
            ({'printer_size': '100'}, 'settings_printer_size_invalid'),
            ({'print_copies': 5}, 'settings_copies_invalid'),
            ({'bill_language': 'fr'}, 'settings_bill_language_invalid'),
            ({'default_qty_mode': 'box'}, 'settings_qty_mode_invalid'),
            ({'udhaar_limit': -100}, 'settings_udhaar_limit_invalid'),
            ({'expiry_alert_days': 0}, 'settings_expiry_days_invalid'),
            ({'expiry_alert_days': 400}, 'settings_expiry_days_invalid'),
            ({'low_stock_default': -1}, 'settings_low_stock_invalid'),
            ({'auto_backup_time': '25:99'}, 'settings_backup_time_invalid'),
            ({'language': 'fr'}, 'settings_language_invalid'),
            ({'font_size': 'huge'}, 'settings_font_size_invalid'),
            ({'fbr': {'mode': 'live'}}, 'fbr_mode_invalid'),
            ({'fbr': {'tax_pct': 150}}, 'tax_pct_invalid'),
        ]
        for data, error in cases:
            with self.assertRaises(PosError) as cm:
                self.save(shop_name='BAD NAME', **data)
            self.assertEqual(str(cm.exception), error, data)
            self.assertEqual(self.db.pos_settings()['shop_name'], 'TEST Medical')

    def test_logo_size_limit(self):
        big = 'data:image/png;base64,' + base64.b64encode(
            b'x' * (201 * 1024)).decode()
        with self.assertRaises(PosError) as cm:
            self.save(shop_logo=big)
        self.assertEqual(str(cm.exception), 'settings_logo_too_large')
        self.assertEqual(self.save(shop_logo=PNG_1PX)['shop_logo'], PNG_1PX)
        self.assertEqual(self.save(shop_logo='')['shop_logo'], '')

    # ---- bill par asal asar ----
    def _sale(self):
        return self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 10, 'mode': 'unit'}],
                                   paid=50, customer_id=1)

    def test_bill_header_generic_footer_settings(self):
        self.save(shop_name='TEST Medical', shop_name_ur='ٹیسٹ میڈیکل',
                  shop_whatsapp='0300-7654321', shop_licence='LIC-1',
                  shop_licence_category='8B',
                  shop_pharmacist_name='TEST Pharmacist',
                  return_policy='Wapsi 7 din bill ke saath')
        sale = self._sale()
        txt = receipt_text(sale, width=48)
        self.assertIn('TEST Medical', txt)
        self.assertIn('WhatsApp: 0300-7654321', txt)
        self.assertIn('Licence No: LIC-1 (Form 8(B))', txt)
        self.assertIn('Pharmacist: TEST Pharmacist', txt)
        self.assertNotIn('ٹیسٹ میڈیکل', txt)       # thermal par Urdu naam nahi
        self.assertNotIn('Generic:', txt)          # default band
        self.assertIn('Wapsi 7 din', txt)
        a4 = receipt_text(sale, width=80, urdu_name=True)
        self.assertIn('ٹیسٹ میڈیکل', a4)           # A4/browser par Urdu naam
        wa = whatsapp_text(sale)
        self.assertIn('ٹیسٹ میڈیکل', wa)
        self.assertIn('Wapsi 7 din', wa)
        # generic ON + footer OFF
        self.save(bill_show_generic=True, bill_show_footer=False)
        sale2 = self._sale()
        txt2 = receipt_text(sale2, width=48)
        self.assertIn('Generic: Demo Generic A', txt2)
        self.assertNotIn('Wapsi 7 din', txt2)
        self.assertNotIn('Shukriya', txt2)
        self.assertIn('Generic: Demo Generic A', whatsapp_text(sale2))

    def test_bill_language_urdu_thermal_roman_a4_script(self):
        self.save(shop_name='TEST Medical', shop_name_ur='ٹیسٹ میڈیکل',
                  bill_language='ur')
        sale = self._sale()
        thermal = receipt_text(sale, width=48)
        self.assertIn('Ada Shuda', thermal)        # Roman Urdu labels
        self.assertIn('Baqi Udhaar', thermal)
        thermal.encode('cp437')                    # ? nahi banega
        a4 = receipt_text(sale, width=80, urdu_name=True)
        self.assertIn('ادا شدہ', a4)
        self.assertIn('ٹیسٹ میڈیکل', a4)
        wa = whatsapp_text(sale)
        self.assertIn('ادا شدہ', wa)
        self.assertIn('کل رقم', wa)

    # ---- counter asar ----
    def test_udhaar_limit_sale_rokta_hai(self):
        self.save(udhaar_limit=150)
        with self.assertRaises(PosError) as cm:    # due 200 > limit 150
            self.db.create_sale(self.counter,
                                [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                paid=100, customer_id=1)
        self.assertEqual(str(cm.exception), 'udhaar_limit_exceeded')
        self.assertEqual(self.db.one("SELECT COUNT(*) n FROM sales")['n'], 0)
        sale = self.db.create_sale(self.counter,   # due 100 <= 150
                                   [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                   paid=200, customer_id=1)
        self.assertEqual(sale['balance'], 100)
        with self.assertRaises(PosError):          # 100 + 100 > 150
            self.db.create_sale(self.counter,
                                [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                                paid=200, customer_id=1)
        self.save(udhaar_limit=0)                  # 0 = koi limit nahi
        self.db.create_sale(self.counter,
                            [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}],
                            paid=0, customer_id=1)

    def test_price_verify_off_sirf_owner_aur_sale_asar(self):
        mid = self.db.add_medicine(brand='TEST Unverified', generic='TEST G',
                                   pack_units=10, strip_units=10,
                                   sale_price_pack=100, mrp_pack=100)
        self.db.conn.execute(
            "UPDATE medicines SET price_verified=0 WHERE id=?", (mid,))
        self.db.conn.commit()
        self.db.receive_goods(mid, 'TEST-B1',
                              (datetime.now() + timedelta(days=300)
                               ).date().isoformat(), 50, 5)
        with self.assertRaises(PosError) as cm:    # default ON: bill band
            self.db.create_sale(self.counter,
                                [{'medicine_id': mid, 'qty': 1, 'mode': 'strip'}],
                                paid=100)
        self.assertEqual(str(cm.exception), 'price_not_verified')
        with self.assertRaises(PosError) as cm:    # counter OFF nahi kar sakta
            self.db.save_pos_settings({'price_verify_required': False},
                                      staff_id=2, actor_role='counter')
        self.assertEqual(str(cm.exception), 'price_verify_owner_only')
        self.save(price_verify_required=False)     # owner OFF kare to bill bane
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': mid, 'qty': 1, 'mode': 'strip'}],
                                   paid=100)
        self.assertEqual(sale['total'], 100)
        actions = [r['action'] for r in self.db.audit_log_list()]
        self.assertIn('pos_settings_saved', actions)

    def test_expiry_alert_days_dashboard_asar(self):
        a = self.db.expiry_alerts()                # default 30: sirf 25-din batch
        self.assertEqual(a['alert_days'], 30)
        self.assertEqual(len(a['alert']), 1)
        self.assertEqual(self.db.dashboard()['near_expiry_count'], 2)  # +expired
        self.save(expiry_alert_days=90)
        a = self.db.expiry_alerts()
        self.assertEqual(len(a['alert']), 3)       # 25 + 55 + 80 din
        d = self.db.dashboard()
        self.assertEqual(d['near_expiry_count'], 4)
        self.assertEqual(d['expiry_alert_days'], 90)
        self.assertEqual(len(a['d30']), 1)         # buckets barqarar

    def test_low_stock_default_floor(self):
        names = [m['brand'] for m in self.db.low_stock()]
        self.assertNotIn('DEMO Dawa A 500mg', names)   # stock 500, limit 100
        self.save(low_stock_default=600)               # default zyada = alert
        low = {m['brand']: m for m in self.db.low_stock()}
        self.assertIn('DEMO Dawa A 500mg', low)
        self.assertEqual(low['DEMO Dawa A 500mg']['effective_low_stock_units'], 600)
        # dawaai ki apni zyada limit barqarar rehti hai
        self.save(low_stock_default=5)
        med = [m for m in self.db.stock_list()
               if m['brand'] == 'DEMO Dawa A 500mg'][0]
        self.assertEqual(med['effective_low_stock_units'], 100)

    # ---- print asar ----
    def test_cash_drawer_aur_copies_escpos(self):
        kick = b'\x1bp\x00\x19\xfa'
        self.assertIn(kick, escpos_bytes('Bill', drawer_kick=True))
        self.assertNotIn(kick, escpos_bytes('Bill', drawer_kick=False))
        device = os.path.join(self.tmp.name, 'printer.out')
        r = print_receipt_escpos('Bill', device=device, drawer_kick=False,
                                 copies=2)
        self.assertTrue(r['ok'])
        data = open(device, 'rb').read()
        self.assertEqual(data.count(b'Bill'), 2)       # 2 copies
        self.assertNotIn(kick, data)

    # ---- backup asar ----
    def test_auto_backup_waqt_par_aur_last_time(self):
        folder = os.path.join(self.tmp.name, 'auto-backups')
        self.save(auto_backup=True, auto_backup_time='21:00',
                  backup_folder=folder)
        before = datetime.now().replace(hour=20, minute=0)
        self.assertIsNone(self.db.auto_backup_if_due(
            self.tmp.name, now=before))                # waqt nahi aaya
        after = datetime.now().replace(hour=22, minute=0)
        path = self.db.auto_backup_if_due(self.tmp.name, now=after)
        self.assertTrue(path and os.path.isfile(path))
        self.assertEqual(os.path.dirname(path), folder)  # settings folder
        s = self.db.pos_settings()
        self.assertTrue(s['last_backup_at'])
        self.assertEqual(s['last_backup_file'], os.path.basename(path))
        self.assertIsNone(self.db.auto_backup_if_due(
            self.tmp.name, now=after))                 # aaj ka ho gaya
        self.save(auto_backup=False)
        tomorrow = after + timedelta(days=1)
        self.assertIsNone(self.db.auto_backup_if_due(
            self.tmp.name, now=tomorrow))              # band hai

    def test_manual_backup_last_time_record(self):
        dest = self.db.backup(os.path.join(self.tmp.name, 'bk'))
        s = self.db.pos_settings()
        self.assertEqual(s['last_backup_file'], os.path.basename(dest))
        self.assertTrue(s['last_backup_at'])

    def test_public_settings_hassas_maloomat_nahi(self):
        self.save(udhaar_limit=9999, backup_folder='/secret/path',
                  fbr={'ntn': '1234567-8', 'token': 'secret-token-9999'})
        pub = self.db.public_settings()
        self.assertNotIn('udhaar_limit', pub)
        self.assertNotIn('backup_folder', pub)
        self.assertNotIn('fbr', pub)
        self.assertNotIn('secret', json.dumps(pub))
        self.assertIn('printer_size', pub)
        self.assertIn('default_qty_mode', pub)


# ---- HTTP: owner-only endpoint, counter ko sirf zaroori settings ----
_http_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ.setdefault('PHARMACY_DB', os.path.join(_http_tmp.name, 'http.db'))
os.environ.setdefault('PHARMACY_BACKUP_DIR',
                      os.path.join(_http_tmp.name, 'backups'))


class SettingsHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import app as appmod
        from http.server import ThreadingHTTPServer
        cls.app = appmod
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), appmod.H)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def req(self, method, path, body=None, cookie=''):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        headers = {'Content-Type': 'application/json'}
        if cookie:
            headers['Cookie'] = cookie
        conn.request(method, path,
                     json.dumps(body) if body is not None else None, headers)
        r = conn.getresponse()
        data = r.read()
        conn.close()
        return r.status, json.loads(data or b'{}'), r.getheader('Set-Cookie') or ''

    def login(self, staff_id, pin):
        code, body, cookie = self.req('POST', '/api/login',
                                      {'staff_id': staff_id, 'pin': pin})
        self.assertEqual(code, 200, body)
        return cookie.split(';')[0]

    def test_pos_settings_owner_only_counter_public(self):
        c = self.login(2, '2222')
        code, _, _ = self.req('GET', '/api/pos-settings', cookie=c)
        self.assertEqual(code, 403)
        code, _, _ = self.req('POST', '/api/pos-settings',
                              {'price_verify_required': False}, c)
        self.assertEqual(code, 403)
        code, me, _ = self.req('GET', '/api/me', cookie=c)
        self.assertEqual(code, 200)
        self.assertIn('printer_size', me['settings'])
        self.assertNotIn('udhaar_limit', me['settings'])
        self.assertNotIn('fbr', me['settings'])
        o = self.login(1, '1234')
        code, body, _ = self.req('GET', '/api/pos-settings', cookie=o)
        self.assertEqual(code, 200, body)
        self.assertIn('staff', body)
        self.assertIn('backups', body)
        code, body, _ = self.req('POST', '/api/pos-settings',
                                 {'shop_phone': 'abc'}, o)
        self.assertEqual(code, 400)
        self.assertEqual(body['error'], 'settings_phone_invalid')
        code, body, _ = self.req('POST', '/api/pos-settings',
                                 {'default_qty_mode': 'pack'}, o)
        self.assertEqual(code, 200, body)
        self.assertEqual(body['settings']['default_qty_mode'], 'pack')
        # sale jawab mein A4 receipt + settings (auto print ke liye)
        code, sale, _ = self.req('POST', '/api/sale',
                                 {'items': [{'medicine_id': 1, 'qty': 1,
                                             'mode': 'strip'}], 'paid': 30}, c)
        self.assertEqual(code, 200, sale)
        self.assertIn('receipt_a4', sale)
        self.assertEqual(sale['settings']['default_qty_mode'], 'pack')
        # purani values wapas (shared app DB doosre tests ko na bigaade)
        self.req('POST', '/api/pos-settings',
                 {'default_qty_mode': 'strip'}, o)


if __name__ == '__main__':
    unittest.main(verbosity=2)
