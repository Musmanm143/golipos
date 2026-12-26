"""CEO plan 30 din tests: FBR queue/mock, distributor bonus, WhatsApp, QR."""
import os, sys, tempfile, unittest
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import (PharmacyDB, PosError, seed_demo, receipt_text, whatsapp_text,
                  whatsapp_link, qr_matrix, qr_svg, _rs_ecc, _GF_EXP, _gf_mul)


def exp(days):
    return (date.today() + timedelta(days=days)).isoformat()


class FbrDistributorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = PharmacyDB(os.path.join(self.tmp, 'test.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')

    def tearDown(self):
        self.db.conn.close()

    def sale(self, paid=300):
        return self.db.create_sale(self.owner,
            [{'medicine_id': 1, 'qty': 1, 'mode': 'pack'}], paid=paid)

    # ---- FBR ----
    def test_01_fbr_off_by_default_no_queue(self):
        sale = self.sale()
        self.assertNotIn('fbr', sale)
        self.assertEqual(self.db.fbr_queue_counts()['pending'], 0)

    def test_02_mock_queue_pending_then_sent_with_mock_number(self):
        self.db.save_fbr_settings(enabled=True, mode='mock', pos_id='ABC123')
        sale = self.sale()
        self.assertEqual(sale['fbr']['status'], 'pending')
        self.assertIn('FBR PENDING', receipt_text(sale))
        result = self.db.fbr_process_queue()
        self.assertEqual(result['sent'], 1)
        row = self.db.fbr_for_sale(sale['sale_id'])
        self.assertEqual(row['status'], 'sent')
        self.assertTrue(row['fbr_invoice_no'].startswith('MOCK-ABC123-'))
        self.assertIn(row['fbr_invoice_no'], row['qr_payload'])

    def test_03_sandbox_without_credentials_stays_pending(self):
        self.db.save_fbr_settings(enabled=True, mode='sandbox')
        sale = self.sale()
        result = self.db.fbr_process_queue()
        self.assertEqual(result['pending'], 1)
        row = self.db.fbr_for_sale(sale['sale_id'])
        self.assertEqual(row['status'], 'pending')
        self.assertIn('sandbox_credentials_missing', row['last_error'])
        self.assertEqual(row['attempts'], 1)

    def test_04_token_encrypted_and_masked(self):
        cfg = self.db.save_fbr_settings(enabled=True, mode='sandbox',
                                        token='secret-token-9876')
        self.assertTrue(cfg['token_set'])
        self.assertEqual(cfg['token_masked'], '****9876')
        stored = self.db.get_setting('fbr_token_enc')
        self.assertNotIn('secret-token', stored)
        # khali token par purana mehfooz
        cfg2 = self.db.save_fbr_settings(enabled=True, mode='sandbox')
        self.assertEqual(cfg2['token_masked'], '****9876')

    def test_05_tax_off_default_on_when_owner_sets(self):
        sale = self.sale()
        self.assertEqual(sale['tax_amount'], 0)
        self.assertEqual(sale['total'], 300)
        self.db.save_fbr_settings(tax_enabled=True, tax_pct=10)
        sale2 = self.sale(paid=330)
        self.assertEqual(sale2['tax_amount'], 30)
        self.assertEqual(sale2['total'], 330)
        self.assertIn('Tax/GST 10%', receipt_text(sale2))

    # ---- Distributor bonus ----
    def test_06_bonus_landed_cost_and_khata(self):
        # 100 units TP Rs10, 10% discount, bonus 10 (10+1), other 0
        # payable 900, total 110, landed 8.1818
        bid = self.db.receive_goods(1, 'BONUS-B1', exp(300), 100, 0,
            supplier_id=1, tp_per_unit=10, discount_pct=10, bonus_qty=10,
            scheme_note='10+1')
        batch = self.db.one("SELECT * FROM batches WHERE id=?", (bid,))
        self.assertEqual(batch['qty_units'], 110)
        self.assertEqual(batch['bonus_qty'], 10)
        self.assertAlmostEqual(batch['cost_per_unit'], 8.1818, places=3)
        rec = self.db.one("SELECT * FROM goods_receipts WHERE batch_id=?", (bid,))
        self.assertEqual(rec['purchased_qty'], 100)
        self.assertEqual(rec['payable'], 900)
        self.assertEqual(rec['discount_amount'], 100)
        # supplier khata: demo receive pehle se tha, bonus wala sirf 900 badha
        entries = self.db.q("SELECT amount,note FROM khata WHERE ref=?", (f'GR-{bid}',))
        self.assertEqual(entries[0]['amount'], 900)
        self.assertIn('bonus 10', entries[0]['note'])

    def test_07_old_receive_path_unchanged(self):
        bid = self.db.receive_goods(2, 'OLD-B1', exp(300), 10, 180, supplier_id=1)
        batch = self.db.one("SELECT * FROM batches WHERE id=?", (bid,))
        self.assertEqual((batch['qty_units'], batch['cost_per_unit']), (10, 180))

    def test_08_expiry_claims(self):
        self.db.receive_goods(1, 'CLAIM-B1', exp(20), 50, 0, supplier_id=1,
                              tp_per_unit=10, bonus_qty=0)
        claims = self.db.expiry_claims(within_days=90)
        rows = [r for r in claims['rows'] if r['batch_no'] == 'CLAIM-B1']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['claim_value'], 500)
        self.assertGreater(claims['total_claim_value'], 0)
        self.assertTrue(claims['by_supplier'])

    # ---- WhatsApp ----
    def test_09_whatsapp_link_pk_number(self):
        link = whatsapp_link('03000000000', 'Bill #1 total Rs 300')
        self.assertTrue(link.startswith('https://wa.me/923076004339?text='))
        self.assertEqual(whatsapp_link('', 'x'), '')

    def test_10_udhaar_reminders(self):
        cust = self.db.add_party('customer', 'Test Customer', '0300-1234567')
        self.db.khata_entry('customer', cust, 'debit', 1500, 'Udhaar sale')
        rows = self.db.udhaar_reminders()
        mine = [r for r in rows if r['id'] == cust]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]['balance'], 1500)
        self.assertIn('1,500.00', mine[0]['message'])
        self.assertIn('wa.me/923001234567', mine[0]['wa_link'])

    def test_11_whatsapp_bill_fbr_pending_note(self):
        self.db.save_fbr_settings(enabled=True, mode='mock')
        sale = self.sale()
        self.assertIn('FBR invoice pending', whatsapp_text(sale))

    # ---- QR ----
    def test_12_qr_rs_syndrome_and_format(self):
        def poly_eval(coeffs, x):
            y = 0
            for c in coeffs:
                y = _gf_mul(y, x) ^ c
            return y
        data = list(range(1, 30))
        ecc = _rs_ecc(data, 16)
        self.assertTrue(all(poly_eval(data + ecc, _GF_EXP[i]) == 0
                            for i in range(16)))
        m = qr_matrix('HELLO WORLD')
        self.assertEqual(len(m), 21)
        pos = [(8,0),(8,1),(8,2),(8,3),(8,4),(8,5),(8,7),(8,8),(7,8),
               (5,8),(4,8),(3,8),(2,8),(1,8),(0,8)]
        fmt = ''.join('1' if m[y][x] else '0' for x, y in pos)
        self.assertEqual(fmt, '101010000010010')  # ECC M, mask 0
        self.assertIn('<svg', qr_svg('FBR-MOCK|TEST'))

    def test_13_migration_old_db_columns(self):
        # naye columns maujood hain (purani DB par bhi init se add hote hain)
        for table, col in [('sales', 'tax_amount'),
                           ('goods_receipts', 'bonus_qty'),
                           ('batches', 'bonus_qty')]:
            cols = {r[1] for r in self.db.conn.execute(f"PRAGMA table_info({table})")}
            self.assertIn(col, cols)


if __name__ == '__main__':
    unittest.main()
