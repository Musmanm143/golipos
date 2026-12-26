"""Upgrade 2026-12-15: order proposal, expiry claim WhatsApp/print,
refill reminder, owner mobile (read-only), din ka khulasa, dead stock,
customer history, barcode labels. Menu 6 bare hisse, RBAC barqarar."""
import http.client, json, os, sys, tempfile, threading, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import (PharmacyDB, PosError, seed_demo, code128_values,
                  code128_svg, CODE128_PATTERNS)

APP = open(os.path.join(os.path.dirname(__file__), '..', 'app.py'),
           encoding='utf-8').read()
TODAY = date.today()


def days_ago(n):
    return (TODAY - timedelta(days=n)).isoformat()


def days_ahead(n):
    return (TODAY + timedelta(days=n)).isoformat()


class UpgradeCoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.sup = self.db.one("SELECT id FROM suppliers ORDER BY id LIMIT 1")['id']
        self.sup2 = self.db.add_party('supplier', 'Doosra Distributor',
                                      '0321-7654321')
        self.cust = self.db.add_party('customer', 'Ahmed Raza', '0300-1234567')

    def tearDown(self):
        self.tmp.cleanup()

    def med(self, brand, stock, cost=2.0, price=300, pack=100, low=50,
            supplier=None, expiry_days=300, received_days_ago=0, **kw):
        mid = self.db.add_medicine(
            brand=brand, generic='Test Generic', company='Test Co',
            pack_units=pack, strip_units=10, unit_name='tablet',
            mrp_pack=price, sale_price_pack=price, low_stock_units=low, **kw)
        bid = self.db.receive_goods(mid, f'B-{mid}', days_ahead(expiry_days),
                                    stock, cost,
                                    supplier if supplier is not None else self.sup)
        if received_days_ago:
            self.db.conn.execute(
                "UPDATE batches SET received_date=? WHERE id=?",
                (days_ago(received_days_ago), bid))
            self.db.conn.commit()
        return mid

    def sell(self, mid, qty, days_ago_n=0, customer=None, paid=100000):
        sale = self.db.create_sale(
            self.owner, [{'medicine_id': mid, 'qty': qty, 'mode': 'unit'}],
            paid=paid, customer_id=customer,
            patient_name='Ahmed' if customer else '',
            doctor_name='Dr Test' if customer else '')
        if days_ago_n:
            self.db.conn.execute(
                "UPDATE sales SET created_at=? WHERE id=?",
                (days_ago(days_ago_n) + 'T10:00:00', sale['sale_id']))
            self.db.conn.commit()
        return sale

    # 1. Order proposal -------------------------------------------------
    def test_order_proposal_bikri_raftaar_se_hisaab(self):
        mid = self.med('Tez Dawa', 120, cost=2.0)       # usable 120
        self.sell(mid, 90, days_ago_n=5)                # 90/30 = 3 rozana
        # usable 30, cover 30 target 90, need 60 -> 1 pack (100), Rs 200
        d = self.db.order_proposal(cover_days=30)
        rows = [r for g in d['groups'] for r in g['items']
                if r['medicine_id'] == mid]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r['usable_units'], r['sold_history']), (30, 90))
        self.assertEqual(r['daily_rate'], 3.0)
        self.assertEqual(r['days_cover'], 10.0)
        self.assertEqual((r['suggested_units'], r['suggested_packs'],
                          r['order_units']), (60, 1, 100))
        self.assertEqual(r['est_cost'], 200.0)
        self.assertIn('3.00/din', r['wajah'])

    def test_order_proposal_return_net_aur_supplier_group_wa(self):
        mid = self.med('Wapsi Dawa', 100, supplier=self.sup2)
        sale = self.sell(mid, 90, days_ago_n=3)
        ret = self.db.create_return(self.owner, sale['sale_id'],
                                    [{'medicine_id': mid, 'qty_units': 30}])
        self.db.conn.execute(
            "UPDATE sale_returns SET created_at=? WHERE id=?",
            (days_ago(2) + 'T11:00:00', ret['return_id']))
        self.db.conn.commit()
        d = self.db.order_proposal(cover_days=30)
        g = [g for g in d['groups'] if g['supplier_id'] == self.sup2][0]
        r = [x for x in g['items'] if x['medicine_id'] == mid][0]
        self.assertEqual(r['sold_history'], 60)          # 90 - 30 return
        self.assertEqual(r['daily_rate'], 2.0)
        self.assertIn('Wapsi Dawa', g['message'])
        self.assertTrue(g['wa_link'].startswith('https://wa.me/923217654321'))
        self.assertIn('ORDER PROPOSAL', g['print_text'])
        self.assertIn('easyraho.com', g['print_text'])   # credit line

    def test_order_proposal_bikri_na_ho_to_limit_tak_expire_alag(self):
        mid = self.med('Sust Dawa', 10, low=50)          # usable 10
        self.db.receive_goods(mid, 'B-EXP', days_ago(5), 500, 2.0, self.sup)
        d = self.db.order_proposal()
        r = [x for g in d['groups'] for x in g['items']
             if x['medicine_id'] == mid][0]
        self.assertEqual(r['usable_units'], 10)          # expire nahi gina
        self.assertEqual(r['expired_units'], 500)
        self.assertEqual(r['suggested_units'], 40)       # limit 50 tak
        self.assertIn('bikri record nahi', r['wajah'])

    # 2. Expiry claim ----------------------------------------------------
    def test_expiry_claim_supplier_wise_rakam_wa_print(self):
        mid = self.med('Claim Dawa', 100, cost=3.0, expiry_days=-10,
                       supplier=self.sup2)               # expire: Rs 300
        self.db.receive_goods(mid, 'B-NEAR', days_ahead(20), 50, 3.0,
                              self.sup2)                 # near: Rs 150
        d = self.db.expiry_claims(within_days=90)
        g = [g for g in d['by_supplier'] if g['supplier_id'] == self.sup2][0]
        self.assertEqual(g['claim_value'], 450.0)
        self.assertEqual(g['expired_value'], 300.0)
        self.assertEqual(g['near_expiry_value'], 150.0)
        self.assertIn('Claim Dawa', g['message'])
        self.assertIn('Rs 450.00', g['message'])
        self.assertTrue(g['wa_link'].startswith('https://wa.me/923217654321'))
        self.assertIn('EXPIRY CLAIM', g['print_text'])
        statuses = {r['status'] for r in g['items']}
        self.assertEqual(statuses, {'expired', 'near_expiry'})

    # 3. Refill reminder --------------------------------------------------
    def test_refill_waqfa_bunyaad(self):
        mid = self.med('Refill Dawa', 500)
        self.sell(mid, 30, days_ago_n=60, customer=self.cust)
        self.sell(mid, 30, days_ago_n=30, customer=self.cust)
        rows = [r for r in self.db.refill_reminders()['rows']
                if r['medicine_id'] == mid]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['days_left'], 0)
        self.assertIn('waqfa 30 din', rows[0]['basis'])
        self.assertIn('Refill Dawa', rows[0]['message'])
        self.assertTrue(rows[0]['wa_link'].startswith(
            'https://wa.me/923001234567'))

    def test_refill_andaaza_aur_rx_note_aur_hadd(self):
        rx = self.med('Rx Refill', 500, requires_prescription=1)
        self.sell(rx, 30, days_ago_n=25, customer=self.cust)
        fresh = self.med('Taza Dawa', 500)
        self.sell(fresh, 30, days_ago_n=1, customer=self.cust)  # abhi nahi
        old = self.med('Purani Dawa', 500)
        self.sell(old, 10, days_ago_n=90, customer=self.cust)   # boht purani
        rows = self.db.refill_reminders(horizon_days=7)['rows']
        by_med = {r['medicine_id']: r for r in rows}
        self.assertIn(rx, by_med)
        self.assertEqual(by_med[rx]['days_left'], 5)
        self.assertIn('andaaza', by_med[rx]['basis'])
        self.assertIn('nuskha', by_med[rx]['message'])
        self.assertNotIn(fresh, by_med)
        self.assertNotIn(old, by_med)

    # 5. Din ka khulasa ---------------------------------------------------
    def test_day_summary_sale_munafa_udhaar_cash_expiry(self):
        mid = self.med('Khulasa Dawa', 1000, cost=2.0, price=300)
        self.sell(mid, 100)                       # sale 300, laagat 200
        self.sell(mid, 100, customer=self.cust, paid=100)   # udhaar 200
        self.db.khata_entry('customer', self.cust, 'credit', 50,
                            'wasooli', staff_id=1)
        self.db.khata_entry('supplier', self.sup, 'credit', 30,
                            'adaigi', staff_id=1)
        d = self.db.day_summary()
        self.assertEqual(d['sales_total'], 600.0)
        self.assertEqual(d['profit'], 200.0)      # 600 - 400 laagat
        self.assertEqual(d['udhaar_today'], 200.0)
        self.assertEqual(d['udhaar_collected'], 50.0)
        # bill cash 300+100=400, + wasooli 50 - supplier 30 = 420
        self.assertEqual(d['cash_expected'], 420.0)
        self.assertEqual(d['customer_udhaar_total'], 150.0)
        self.assertGreaterEqual(d['expiry']['expired_batches'], 1)  # DEMO
        self.assertIn('DIN KA KHULASA', d['print_text'])
        self.assertIn('Munafa: Rs 200.00', d['print_text'])
        self.assertIn('easyraho.com', d['print_text'])

    # 6. Dead stock --------------------------------------------------------
    def test_dead_stock_band_paisa_nayi_stock_nahi(self):
        dead = self.med('Dead Dawa', 100, cost=5.0, received_days_ago=200)
        sold_old = self.med('Purani Biki', 100, cost=4.0,
                            received_days_ago=200)
        self.sell(sold_old, 10, days_ago_n=100)   # 90 stock, Rs 360
        self.med('Nayi Stock', 100, cost=9.0)     # aaj aayi, dead nahi
        fresh = self.med('Taza Biki', 100, cost=9.0, received_days_ago=200)
        self.sell(fresh, 10, days_ago_n=1)        # kal biki, dead nahi
        d = self.db.dead_stock(days=90)
        by_id = {r['medicine_id']: r for r in d['rows']}
        self.assertEqual(by_id[dead]['tied_value'], 500.0)
        self.assertEqual(by_id[dead]['never_sold'], 1)
        self.assertEqual(by_id[sold_old]['tied_value'], 360.0)
        self.assertEqual(by_id[sold_old]['days_since_sale'], 100)
        self.assertNotIn(fresh, by_id)
        self.assertTrue(all(r['brand'] != 'Nayi Stock' for r in d['rows']))
        self.assertGreaterEqual(d['total_tied'], 860.0)
        self.assertIn('DEAD STOCK', d['print_text'])

    # 7. Customer history --------------------------------------------------
    def test_customer_history_hifazat_flags(self):
        ok = self.med('History Dawa', 500)
        self.sell(ok, 20, days_ago_n=10, customer=self.cust)
        self.sell(ok, 30, days_ago_n=2, customer=self.cust)
        rx = self.med('History Rx', 500, requires_prescription=1,
                      controlled=1)
        self.sell(rx, 10, days_ago_n=3, customer=self.cust)
        unver = self.med('History Unverified', 500)
        self.sell(unver, 10, days_ago_n=3, customer=self.cust)
        self.db.conn.execute(
            "UPDATE medicines SET price_verified=0 WHERE id=?", (unver,))
        empty = self.med('History Empty', 10)
        self.sell(empty, 10, days_ago_n=3, customer=self.cust)
        self.db.conn.commit()
        h = self.db.customer_history(self.cust)
        by_id = {r['medicine_id']: r for r in h['items']}
        self.assertEqual(by_id[ok]['last_qty_units'], 30)
        self.assertEqual(by_id[ok]['times_bought'], 2)
        self.assertEqual(by_id[ok]['can_add'], 1)
        self.assertEqual(by_id[rx]['rx_note'], 'prescription_required')
        self.assertEqual(by_id[unver]['can_add'], 0)
        self.assertEqual(by_id[unver]['block_reason'], 'price_not_verified')
        self.assertEqual(by_id[empty]['can_add'], 0)
        self.assertEqual(by_id[empty]['block_reason'], 'out_of_stock')
        self.assertTrue(h['bills'])
        with self.assertRaises(PosError):
            self.db.customer_history(99999)
        # History se bill: Rx baghair patient/doctor phir bhi rukta hai
        with self.assertRaises(PosError) as cm:
            self.db.create_sale(self.owner,
                                [{'medicine_id': rx, 'qty': 10, 'mode': 'unit'}],
                                paid=1000, customer_id=self.cust)
        self.assertEqual(str(cm.exception), 'prescription_required')

    # 4. Owner summary -----------------------------------------------------
    def test_owner_summary_read_only_data(self):
        d = self.db.owner_summary()
        self.assertTrue(d['read_only'])
        self.assertGreater(d['stock_value'], 0)
        self.assertIn('profit', d['today'])
        self.assertIn('top_debtors', d)
        self.assertIn('low_stock', d)

    # 8. Barcode labels ------------------------------------------------------
    def test_code128_table_aur_checksum(self):
        self.assertEqual(len(CODE128_PATTERNS), 107)
        self.assertEqual(len(set(CODE128_PATTERNS)), 107)
        for i, p in enumerate(CODE128_PATTERNS):
            self.assertEqual(sum(int(c) for c in p),
                             13 if i == 106 else 11, (i, p))
        self.assertEqual(code128_values('A'), [104, 33, 34, 106])
        svg = code128_svg('DEMO-001')
        self.assertIn('<svg', svg)
        self.assertIn('<rect', svg)
        with self.assertRaises(PosError):
            code128_svg('اردو')
        with self.assertRaises(PosError):
            code128_svg('')

    def test_barcode_labels_missing_assign_audit_scan(self):
        mid = self.med('Bina Barcode', 50)
        d = self.db.barcode_labels()
        self.assertIn(mid, [m['medicine_id'] for m in d['missing_barcode']])
        r = self.db.assign_internal_barcode(mid, staff_id=1)
        self.assertEqual(r['barcode'], f'POS{mid:06d}')
        self.assertFalse(r['already'])
        r2 = self.db.assign_internal_barcode(mid, staff_id=1)
        self.assertTrue(r2['already'])            # maujooda nahi badla
        found = self.db.by_barcode(r['barcode'])  # scan se wohi dawaai
        self.assertEqual(found['id'], mid)
        d2 = self.db.barcode_labels(medicine_ids=[mid], copies=3)
        self.assertEqual(d2['labels'][0]['copies'], 3)
        self.assertIn('<svg', d2['labels'][0]['svg'])
        actions = [a['action'] for a in self.db.audit_log_list()]
        self.assertIn('barcode_assigned', actions)


class UpgradeUiContractTest(unittest.TestCase):
    def test_menu_6_hisse_naye_screens_submenu_mein(self):
        # Upgrade hissa 2: naye screens bhi inhi 6 hisson ke sub-menu mein
        self.assertIn("['stock','اسٹاک','Stock',['stock','catalogue',"
                      "'order','expiryclaim','labels','expirydiscount']]", APP)
        self.assertIn("['khata','کھاتہ','Khata',['khata','reminders',"
                      "'refill','history','loyalty','suppliersched',"
                      "'cash','cashcount']]", APP)
        self.assertIn("'dashboard','daysummary','reports','charts',"
                      "'deadstock','owner','prescription','controlled'", APP)
        for view in ('async order()', 'async expiryclaim()', 'async labels()',
                     'async refill()', 'async history()',
                     'async daysummary()', 'async deadstock()',
                     'async owner()'):
            self.assertIn(view, APP)

    def test_whatsapp_tayyar_auto_send_nahi_print(self):
        self.assertIn('msgBlock', APP)
        self.assertIn('bindMsgButtons', APP)
        self.assertIn('browserPrintHtml', APP)     # sticker sheet print
        self.assertIn('label-sheet', APP)
        self.assertIn('data-hist', APP)            # sale counter history
        self.assertIn('loadCustHist', APP)

    def test_owner_mobile_page_read_only(self):
        self.assertIn("u.path == '/owner'", APP)
        self.assertIn('/api/owner-login', APP)
        self.assertIn("kind='owner_mobile'", APP)
        self.assertIn("'read_only'", APP)
        self.assertIn('PHARMACY_HOST', APP)


_http_tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ.setdefault('PHARMACY_DB', os.path.join(_http_tmp.name, 'http.db'))
os.environ.setdefault('PHARMACY_BACKUP_DIR',
                      os.path.join(_http_tmp.name, 'backups'))


class UpgradeHttpTest(unittest.TestCase):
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
        try:
            parsed = json.loads(data or b'{}')
        except Exception:
            parsed = {'_text': data.decode('utf-8', 'replace')}
        return r.status, parsed, (r.getheader('Set-Cookie') or '').split(';')[0]

    def login(self, staff_id, pin, path='/api/login'):
        code, body, cookie = self.req('POST', path,
                                      {'staff_id': staff_id, 'pin': pin})
        self.assertEqual(code, 200, body)
        return cookie

    def test_counter_naye_reports_band_history_balance_chhupa(self):
        c = self.login(2, '2222')
        for path in ('/api/order-proposal', '/api/refill-reminders',
                     '/api/day-summary', '/api/dead-stock',
                     '/api/barcode-labels', '/api/owner-summary',
                     '/api/expiry-claims'):
            code, body, _ = self.req('GET', path, cookie=c)
            self.assertEqual(code, 403, (path, body))
        code, body, _ = self.req('POST', '/api/barcode-assign',
                                 {'medicine_id': 1}, c)
        self.assertEqual(code, 403)
        code, body, _ = self.req('GET', '/api/customer-history?id=1', cookie=c)
        self.assertEqual(code, 200, body)
        self.assertIsNone(body['customer']['balance'])
        self.assertEqual(body['customer']['phone'], '')

    def test_owner_mobile_sirf_dekhna_tabdeeli_band(self):
        # Counter owner-login nahi kar sakta
        code, body, _ = self.req('POST', '/api/owner-login',
                                 {'staff_id': 2, 'pin': '2222'})
        self.assertEqual(code, 403)
        self.assertEqual(body['error'], 'owner_only')
        # Owner mobile session: summary chalta hai, baqi sab band
        m = self.login(1, '1234', path='/api/owner-login')
        code, body, _ = self.req('GET', '/api/owner-summary', cookie=m)
        self.assertEqual(code, 200, body)
        self.assertTrue(body['read_only'])
        for method, path, payload in [
                ('GET', '/api/dashboard', None),
                ('GET', '/api/stock', None),
                ('POST', '/api/sale', {'items': [], 'paid': 0}),
                ('POST', '/api/khata', {'party_type': 'customer',
                                        'party_id': 1, 'kind': 'credit',
                                        'amount': 1}),
                ('POST', '/api/backup', {})]:
            code, body, _ = self.req(method, path, payload, m)
            self.assertEqual(code, 403, (method, path, body))
            self.assertEqual(body['error'], 'read_only')
        # Owner page khulta hai
        code, body, _ = self.req('GET', '/owner')
        self.assertEqual(code, 200)
        self.assertIn('Read-only', body.get('_text', ''))

    def test_owner_naye_endpoints_chalte_hain(self):
        o = self.login(1, '1234')
        for path in ('/api/order-proposal?cover=15', '/api/refill-reminders',
                     '/api/day-summary', '/api/dead-stock?days=90',
                     '/api/barcode-labels?copies=2', '/api/expiry-claims'):
            code, body, _ = self.req('GET', path, cookie=o)
            self.assertEqual(code, 200, (path, body))


if __name__ == '__main__':
    unittest.main()
