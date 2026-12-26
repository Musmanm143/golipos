"""GoliPOS branding (owner final naam 2026-12-15): bill/WhatsApp/UI/EXE naam,
credit line barqarar, purana software naam UI/bill mein nahi."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import (PharmacyDB, seed_demo, receipt_text, return_receipt_text,
                  whatsapp_text, BILL_CREDIT_LINE, SOFTWARE_NAME)

BASE = os.path.join(os.path.dirname(__file__), '..')


class GoliPosBrandingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)
        self.counter = self.db.login(2, '2222')
        self.sale = self.db.create_sale(
            self.counter, [{'medicine_id': 1, 'qty': 1, 'mode': 'strip'}], paid=30)

    def tearDown(self):
        self.tmp.cleanup()

    def test_software_naam_golipos(self):
        self.assertEqual(SOFTWARE_NAME, 'GoliPOS')

    def test_bill_header_ke_neeche_golipos_credit_line_barqarar(self):
        for width in (32, 48, 80):
            txt = receipt_text(self.sale, width=width)
            lines = txt.splitlines()
            self.assertIn('GoliPOS', [l.strip() for l in lines[:10]], txt)
            self.assertEqual(txt.count('GoliPOS'), 1)
            self.assertEqual(lines[-1].strip(), BILL_CREDIT_LINE)
            self.assertEqual(txt.count(BILL_CREDIT_LINE), 1)
            self.assertNotIn('PharmacyPOS', txt)
            self.assertNotIn('Pharmacy POS', txt)

    def test_whatsapp_bill_mein_golipos(self):
        wa = whatsapp_text(self.sale)
        self.assertIn('GoliPOS', wa.splitlines()[:5])
        self.assertEqual(wa.splitlines()[-1], BILL_CREDIT_LINE)
        self.assertEqual(wa.count(BILL_CREDIT_LINE), 1)

    def test_return_receipt_mein_golipos(self):
        ret = {'return_id': 1, 'sale_id': self.sale['sale_id'],
               'created_at': self.sale['created_at'], 'staff_name': 'Counter',
               'items': self.sale['items'], 'refund_total': 30.0,
               'khata_credit': 0.0, 'cash_refund': 30.0,
               'shop': self.sale.get('shop')}
        txt = return_receipt_text(ret, width=48)
        self.assertIn('GoliPOS', [l.strip() for l in txt.splitlines()[:10]])
        self.assertEqual(txt.splitlines()[-1].strip(), BILL_CREDIT_LINE)

    def test_ui_wordmark_logo_aur_purana_naam_nahi(self):
        with open(os.path.join(BASE, 'app.py'), encoding='utf-8') as f:
            app = f.read()
        self.assertIn('class="goli-logo"', app)          # goli/tablet SVG icon
        self.assertIn('Goli<span class="pos">POS</span>', app)  # wordmark
        self.assertIn('<title>GoliPOS', app)
        self.assertNotIn('Pharmacy<span', app)
        self.assertNotIn('Pharmacy POS', app)

    def test_exe_naam_golipos(self):
        with open(os.path.join(BASE, 'golipos.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertEqual(spec.count("name='GoliPOS'"), 2)
        with open(os.path.join(BASE, 'build_exe.bat'), encoding='utf-8') as f:
            bat = f.read()
        self.assertIn('golipos.spec', bat)
        self.assertIn(r'dist\GoliPOS\GoliPOS.exe', bat)
        self.assertNotIn('PharmacyPOS', bat)

    def test_backup_file_naam_golipos(self):
        out = self.db.backup(os.path.join(self.tmp.name, 'backups'))
        path = out['file'] if isinstance(out, dict) else out
        self.assertTrue(os.path.basename(path).startswith('golipos-backup-'))


if __name__ == '__main__':
    unittest.main()
