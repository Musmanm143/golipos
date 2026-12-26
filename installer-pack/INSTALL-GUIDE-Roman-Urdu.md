# GoliPOS — Install Guide (Roman Urdu)

## Dukaan ke computer par lagana (5 minute)
1. Poora `GoliPOS` folder dukaan ke computer par copy karo
   (masalan `D:\GoliPOS`). Sirf EXE akeli na uthao — saath wali
   files lazmi hain.
2. `GoliPOS.exe` double-click karo. Ek kaali window khulegi —
   use band NA karo, software usi mein chal raha hai.
3. Browser kholo: **http://127.0.0.1:8765**
4. Pehli dafa Pakistan catalogue (1,991 medicines) khud import hoga,
   thora waqt lagega. Data `data\pharmacy.db` mein banta hai.
5. Desktop par `GoliPOS.exe` ka shortcut bana lo.

## Pehle din lazmi kaam
- [ ] DEMO PIN badlo (🔑 Change PIN button) — demo PIN sab ko pata hai.
- [ ] Dukaan ka naam/settings darj karo.
- [ ] Apna stock import karo (Stock Import screen) ya receive karo.
- [ ] Qeematein tasdeeq karo — baghair tasdeeq bill nahi banta.
- [ ] Printer/scanner test: `PRINTER-SCANNER-CHECKLIST.md` chalao.
- [ ] Backup button se pehla backup lo, USB par bhi copy rakho.

## Rozana istemal
- Subah EXE chalao, browser mein address kholo, PIN se login.
- Bill: dawaai search ya barcode scan, qty, "پورا ادا" ya udhaar.
- Raat ko backup lo. `data` folder ki copy haftay mein ek dafa USB par.

## Masla aye to
- **Browser nahi khulta:** kaali window chal rahi hai? Address sahi
  likha hai? `http://127.0.0.1:8765`
- **EXE khulte hi band:** kaali window mein error parho, screenshot
  bhej do. Antivirus roke to folder whitelist karo (owner se pooch kar).
- **Port busy:** `set PHARMACY_PORT=8766` karke EXE chalao, browser
  mein 8766 wala address kholo.
- **Printer nahi chalta:** browser print hamesha chalta hai. Direct
  thermal ke liye checklist dekho.
- **Data kahan hai:** sab kuch `data\pharmacy.db` mein hai. Ye file
  mehfooz rakho — yehi dukaan ka record hai.

## Hifazat
- PIN kisi ko na batao. Counter staff ka PIN alag, owner ka alag.
- Backup USB par rakho, computer kharab ho to data wapas aa jayega
  (Restore button, sirf owner).
- Internet lazmi nahi — software poora offline chalta hai.
