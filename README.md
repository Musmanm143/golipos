# GoliPOS

Offline pharmacy point-of-sale software for medical stores in Pakistan.
Urdu + English bilingual, keyboard-first billing for fast counter work.

## What it does

- **Billing:** fast medicine billing with search, batch/expiry tracking,
  strip and loose-unit sale, bill printing
- **Catalogue:** 2,836-item Pakistan medicine catalogue (brand, generic,
  company, pack). Prices ship empty on purpose: each shop verifies and
  enters its own prices before billing with them
- **Stock:** purchase, stock in/out, low-stock and expiry alerts
- **Customers and accounts:** customer khata, supplier accounts, daily ledger
- **Guidance:** over-the-counter (OTC) guidance only. It never suggests
  prescription medicines, antibiotics or steroids, and red-flag symptoms
  are directed to a doctor. Guidance content is pending professional
  (FCPS) review
- **Offline first:** Python + SQLite, runs on one shop computer without
  internet; signed licence codes verify offline (public key only in code)

## Run

```
python app.py
```

Windows build instructions are in the installer pack.

## Safety note

GoliPOS is shop software, not medical advice. Prescription medicines must
only be sold against a valid prescription, following DRAP rules.

## License

MIT
