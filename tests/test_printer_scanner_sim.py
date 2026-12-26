"""Printer + scanner SIMULATION tests (asal hardware NOT TESTED).

- ESC/POS bytes: 58mm (32 chars) / 80mm (48 chars), init, cash drawer
  kick, partial cut, lambi line wrap.
- Fake network printer: localhost socket server asal print_receipt_escpos
  ke bytes wasool karta hai (network printer ka simulation).
- Device file print: temp file par bytes.
- Urdu receipt: thermal cp437 par Urdu haroof '?' ban jate hain — is liye
  receipt English/Roman Urdu mein hai; ye hadd test mein wazeh hai.
- Scanner keyboard-wedge simulation: scanner tez type karke Enter bhejta
  hai; yahan by_barcode exact match, whitespace trim, ghalat/partial code
  par None (ghalat dawaai cart mein na jaye).
"""
import os, socket, sys, tempfile, threading, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from core import (PharmacyDB, seed_demo, receipt_text, escpos_bytes,
                  print_receipt_escpos)

SALE = {
    'sale_id': 42, 'created_at': '2026-12-15 10:30:00', 'staff_name': 'Counter',
    'items': [{'brand': 'Panadol Extra Long Brand Name Tablet 500mg Strip',
               'qty_units': 10, 'unit_name': 'tablet', 'line_total': 60.0,
               'batches': [{'batch_no': 'B-123', 'expiry_date': '2027-06-30'}]}],
    'subtotal': 60.0, 'discount_amount': 0, 'discount_pct': 0,
    'tax_amount': 0, 'total': 60.0, 'paid': 100.0, 'due': 0.0,
}


class EscposSimTest(unittest.TestCase):
    def test_80mm_width_and_commands(self):
        b = escpos_bytes(receipt_text(SALE, width=48), width_mm=80)
        self.assertTrue(b.startswith(b'\x1b@'))          # initialize
        self.assertIn(b'\x1bp\x00\x19\xfa', b)           # cash drawer kick
        self.assertTrue(b.endswith(b'\x1dV\x42\x00'))    # partial cut
        body = b[2:-9].decode('cp437')
        self.assertTrue(all(len(l) <= 48 for l in body.split('\n')))
        self.assertIn('NET TOTAL Rs', body)
        self.assertIn('Shukriya / Thank you', body)      # Roman Urdu line

    def test_58mm_width_wrap(self):
        b = escpos_bytes(receipt_text(SALE, width=32), width_mm=58)
        body = b[2:-9].decode('cp437')
        self.assertTrue(all(len(l) <= 32 or 'easyraho.com' in l for l in body.split('\n')))
        self.assertIn('Panadol', body)

    def test_no_drawer_no_cut_options(self):
        b = escpos_bytes('Bill', width_mm=80, drawer_kick=False, cut=False)
        self.assertNotIn(b'\x1bp', b)
        self.assertNotIn(b'\x1dV', b)

    def test_urdu_script_not_on_thermal(self):
        # Hadd wazeh: Urdu script cp437 par '?' banti hai, is liye thermal
        # receipt English/Roman hai. Asal printer par Urdu NOT TESTED.
        b = escpos_bytes('شکریہ', width_mm=80)
        self.assertIn(b'?????', b)

    def test_fake_network_printer_receives_bytes(self):
        received = []
        srv = socket.socket()
        srv.bind(('127.0.0.1', 0))
        srv.listen(1)
        port = srv.getsockname()[1]

        def serve():
            conn, _ = srv.accept()
            data = b''
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            received.append(data)
            conn.close(); srv.close()

        t = threading.Thread(target=serve, daemon=True)
        t.start()
        r = print_receipt_escpos(receipt_text(SALE), width_mm=80,
                                 host='127.0.0.1', port=port)
        t.join(timeout=5)
        self.assertTrue(r['ok'])
        self.assertEqual(r['method'], f'network:127.0.0.1:{port}')
        self.assertTrue(received and received[0].startswith(b'\x1b@'))
        self.assertEqual(len(received[0]), r['bytes'])

    def test_device_file_print(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = os.path.join(tmp, 'printer.bin')
            r = print_receipt_escpos('Bill\nTOTAL Rs 60', width_mm=58,
                                     device=path)
            self.assertTrue(r['ok'])
            data = open(path, 'rb').read()
            self.assertTrue(data.startswith(b'\x1b@'))
            self.assertEqual(len(data), r['bytes'])

    def test_no_printer_fallback_error(self):
        r = print_receipt_escpos('Bill')
        self.assertFalse(r['ok'])
        self.assertEqual(r['error'], 'printer_not_configured')

    def test_unreachable_printer_error_not_crash(self):
        r = print_receipt_escpos('Bill', host='127.0.0.1', port=1)
        self.assertFalse(r['ok'])


class ScannerWedgeSimTest(unittest.TestCase):
    """Keyboard-wedge scanner = tez typing + Enter. UI Enter par
    /api/barcode?code=... bulati hai; yahan wahi by_barcode jaancha hai."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = PharmacyDB(os.path.join(self.tmp.name, 't.db'))
        seed_demo(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_exact_barcode_found(self):
        med = self.db.by_barcode('DEMO-001')
        self.assertEqual(med['brand'], 'DEMO Dawa A 500mg')

    def test_scanner_whitespace_trimmed(self):
        # Kuch scanner code ke aas-paas space/CR bhej dete hain
        self.assertIsNotNone(self.db.by_barcode('  DEMO-002 \r\n'))

    def test_partial_code_rejected(self):
        # 'DEMO' partial hai — ghalat dawaai cart mein nahi jani chahiye
        self.assertIsNone(self.db.by_barcode('DEMO'))

    def test_brand_name_as_code_rejected(self):
        self.assertIsNone(self.db.by_barcode('Dawa A'))

    def test_unknown_and_empty_rejected(self):
        self.assertIsNone(self.db.by_barcode('8901234567890'))
        self.assertIsNone(self.db.by_barcode(''))
        self.assertIsNone(self.db.by_barcode(None))


if __name__ == '__main__':
    unittest.main()
