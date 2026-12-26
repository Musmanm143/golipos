"""Bill format (market): Sr Item Qty Rate Amount, Net Total/Paid/Balance/Change."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import (PharmacyDB, seed_demo, receipt_text, whatsapp_text,
                  bill_item_detail, BILL_CREDIT_LINE, escpos_bytes)


class BillFormatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.owner = self.db.login(1, '1234')
        self.counter = self.db.login(2, '2222')

    def tearDown(self):
        self.tmp.cleanup()

    def test_strip_bill_goliyan_ek_price_total(self):
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=30)
        for width in (48, 32):
            txt = receipt_text(sale, width=width)
            self.assertTrue(all(len(l) <= width or 'easyraho.com' in l for l in txt.splitlines()), txt)
            self.assertRegex(txt, r'Sr\s+Item\s+Qty\s+Rate\s+Amount')
            self.assertNotIn('Goliyan', txt)
            self.assertNotIn('1 Goli', txt)
        # strip sale par bhi goliyan wali qty column mein aati hai
        self.assertRegex(receipt_text(sale, width=48), r'DEMO Dawa A[^\n]*?\s+10\s+3\s+30')
        self.assertRegex(whatsapp_text(sale), r'DEMO Dawa A[^\n]*?\s+10\s+3\s+30')

    def test_pack_and_unit_and_bottle(self):
        sale = self.db.create_sale(self.owner, [
            {'medicine_id': 1, 'qty': 1, 'mode': 'pack'},
            {'medicine_id': 2, 'qty': 1, 'mode': 'unit'},
        ] , discount_pct=5, paid=600)
        txt = receipt_text(sale, width=48)
        self.assertRegex(txt, r'DEMO Dawa A[^\n]*?\s+100\s+3\s+300')
        self.assertRegex(txt, r'DEMO Dawa B Syrup\s+1\s+250\s+250')
        self.assertIn('Discount 5%', txt)
        self.assertIn('NET TOTAL Rs', txt)
        wa = whatsapp_text(sale)
        self.assertRegex(wa, r'DEMO Dawa A[^\n]*?\s+100\s+3\s+300')
        self.assertIn('Discount 5%: -Rs 27.50', wa)

    def test_loose_goliyan(self):
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 10, 'mode': 'unit'}], paid=30)
        self.assertRegex(receipt_text(sale, width=48), r'DEMO Dawa A[^\n]*?\s+10\s+3\s+30')

    def test_58mm_lamba_naam_rakam_nahi_katti(self):
        sale = {'sale_id': 9, 'created_at': '2026-12-15T10:00', 'staff_name': 'Counter',
                'items': [{'brand': 'Bohat Lamba Brand Naam Tablet 500mg Extra Strength',
                           'qty_units': 10, 'unit_name': 'tablet', 'unit_price': 123.45,
                           'line_total': 1234.50,
                           'batches': [{'batch_no': 'B-LONG-123', 'expiry_date': '2027-06-30'}]}],
                'subtotal': 1234.50, 'discount_pct': 0, 'discount_amount': 0,
                'total': 1234.50, 'paid': 1234.50, 'due': 0}
        txt = receipt_text(sale, width=32)
        # Credit line ek hi line mein rehti hai (43 chars, chhota font print par)
        self.assertTrue(all(len(l) <= 32 or l.strip() == BILL_CREDIT_LINE
                            for l in txt.splitlines()), txt)
        self.assertRegex(txt, r'10\s+123\.45\s+1234\.50')
        self.assertIn('Bohat Lamba Brand Naam', txt)
        # Owner hidayat: batch number / expiry bill par nahi aata
        self.assertNotIn('B-LONG-123', txt)
        self.assertNotIn('2027-06-30', txt)
        self.assertNotIn('Batch', txt)

    def test_credit_line_har_bill_ke_aakhir_mein_ek_line(self):
        sale = self.db.create_sale(self.counter,
                                   [{'medicine_id': 1, 'qty': 10, 'mode': 'unit'}], paid=30)
        for width in (32, 48, 80):
            txt = receipt_text(sale, width=width)
            self.assertEqual(txt.splitlines()[-1].strip(), BILL_CREDIT_LINE)
            self.assertEqual(txt.count(BILL_CREDIT_LINE), 1)
        self.assertEqual(whatsapp_text(sale).splitlines()[-1], BILL_CREDIT_LINE)
        # Footer setting band ho tab bhi credit line nahi hatti
        sale2 = dict(sale, shop={'name': 'Test Store', 'show_footer': False})
        self.assertEqual(receipt_text(sale2, width=32).splitlines()[-1].strip(),
                         BILL_CREDIT_LINE)
        # 58mm thermal: chhota Font B, line tootti nahi
        raw = escpos_bytes(receipt_text(sale, width=32), width_mm=58)
        self.assertIn(b'\x1bM\x01', raw)
        self.assertIn(BILL_CREDIT_LINE.encode(), raw)

    def test_detail_fractional_unit_price(self):
        detail = bill_item_detail({'qty_units': 3, 'unit_name': 'tablet',
                                   'unit_price': 3.3333, 'line_total': 10.0})
        self.assertEqual(detail, ('3', '3.3333', '10'))


if __name__ == '__main__':
    unittest.main()
