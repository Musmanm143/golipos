# Printer + Scanner asal test checklist (Roman Urdu)

> **Haalat:** Simulation tests pass hain (ESC/POS bytes 58/80mm, cash
> drawer kick, cut, fake network printer, barcode exact-match).
> **Asal printer/scanner NOT TESTED** — hardware milne par ye checklist
> chalao aur har line par ✔/✘ likho. Model number lazmi note karo.

## A. Thermal printer (58mm / 80mm)
Printer model: ____________  Connection: USB / Network (IP: ________)

1. [ ] Printer ON, paper sahi direction mein, self-test page nikalta hai
       (feed button daba kar ON karne se aksar nikalta hai).
2. [ ] Windows mein printer driver install, test page print hota hai.
3. [ ] Browser print rasta: bill bana kar "Browser Print" — receipt
       saaf, kata hua nahi, total nazar aata hai.
4. [ ] Direct ESC/POS rasta:
       - Network printer: `set PHARMACY_PRINTER_HOST=<printer IP>`
         (port aam tor par 9100), phir EXE chalao.
       - USB printer: Windows par aam tor par browser print hi asaan hai;
         direct ke liye printer share karke device naam dena parta hai.
5. [ ] "Thermal 80mm" button: receipt 80mm paper par poori line ke
       saath, harf katay nahi.
6. [ ] "Thermal 58mm" button: 58mm paper par line wrap sahi, total
       aur due wazeh.
7. [ ] Cash drawer (agar laga hai): print ke saath drawer khulta hai.
8. [ ] Paper cut: receipt khud kat-ti hai (auto-cutter ho to).
9. [ ] Urdu: thermal receipt English/Roman Urdu mein hai (Urdu script
       aam thermal printer par nahi chhapti) — staff ko ye bata do.
10. [ ] Printer band karke print dabao: app browser print par fallback
        karti hai, bill zaya nahi hota.
11. [ ] Lamba bill (10+ items): receipt poori nikalti hai, beech mein
        rukti nahi.

## B. Barcode scanner (USB keyboard-wedge)
Scanner model: ____________

1. [ ] Scanner USB lagao, Notepad khol kar scan karo — number type hota
       hai aur Enter khud aata hai (na aye to scanner manual se
       "Enter suffix / CR suffix" ON karo).
2. [ ] App mein Sale Counter kholo, Barcode wala khana select karo,
       DEMO-001 wala label scan karo (ya apni dawaai ka barcode pehle
       medicine mein darj karo) — dawaai cart mein aa jati hai.
3. [ ] Ek hi dawaai do dafa scan: cart mein qty barhta/line banti hai,
       bill sahi banta hai.
4. [ ] Ghalat/anjaan barcode scan: "Barcode nahi mila" aata hai, ghalat
       dawaai cart mein NAHI aati (exact-match hifazat).
5. [ ] Tez raftaar se 5 scan lagatar: koi scan gum nahi hota.
6. [ ] Barcode wala khana select kiye baghair scan: kya hota hai note
       karo (staff ko pehle khana select karna sikhana hai).
7. [ ] Purana/phata label scan: parhta hai ya nahi, note karo.

## Natija
- Printer: PASS / FAIL — model: ____________ tareekh: ________
- Scanner: PASS / FAIL — model: ____________ tareekh: ________
- Maslay jo mile: ____________________________________________
