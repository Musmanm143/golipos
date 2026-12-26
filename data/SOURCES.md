# Medicine Catalogue — Sources, Licenses, Attribution

Import tareekh: 2026-12-14, cleanup usi din CEO plan par. Sirf data files li
gayi hain, kisi repo ka code run nahi hua. Asal bundled CSV
`tools/clean_catalogue.py` master list (`files/pakistan-medicines-master.csv`,
2,094 rows) se banata hai; `tools/build_catalogue.py` sirf raw GitHub lists
ke liye hai. Asal gintee `catalogue_manifest.json` mein hai.

> ⚠ **Qeemat verify kiye baghair billing na karein.** Imported qeematein purani ho
> sakti hain. Software mein imported dawaai `price_verified=0` ke saath aati hai aur
> asal qeemat confirm kiye baghair us ki sale band rehti hai. Stock bhi zero hai —
> asal batch Goods Receive se dalega.

## Pakistan catalogue (counter sale/search) — cleanup ke baad kul 1,870

Master list 2,094 rows se 224 duplicate hatay (brand+generic+strength+form+
pack+company ek jaisi rows merge). Status: verified 1,507
(Pakistan-available 1,490 + Nayi 17), Verify karna hai 363.
Generic normalize hai (ek salt ek spelling, strength alag field).

| Source | Cleanup ke baad | License / attribution |
|---|---|---|
| RxGuard DRAP records — https://github.com/MuhammadAliEjaz1/rxguard | 1,085 | Repo MIT lekin LICENSE wazeh kehta hai ke DRAP/openFDA data ke huqooq nahi milte — data DRAP registry se scraped hai. Sirf registration facts liye gaye, qeemat koi nahi. **Commercial distribution se pehle DRAP se ijazat/terms confirm karna lazmi hai.** Company "test3" jaisi ghaltiyan saaf kar di gayi hain (Unknown). |
| OpenDoc-Pakistan essential medicines (Pakistan NEML, SRO 1423(I)/2023, WHO Model List 23rd 2023) | 389 | MIT repo + WHO/gazette attribution. |
| OpenDoc-Pakistan marketed products — https://github.com/munsts/OpenDoc-Pakistan | 241 | MIT (Copyright Pakistan Data Commons), attribution lazmi. Qeemat snapshot purana (upstream 2024), billing ke liye nahi. |
| Medigyo curated Pakistani brands — https://github.com/Faizan-khan144/medigyo | 120 | MIT. Brand/ingredient/OTC-Rx curated list. |
| Research sources (nayi/flagship medicines, Phase B audit) | 35 | Har row ka source master CSV mein likha hai (company pages, public listings, market reports). |

## Reference catalogue — HATAYA GAYA (owner faisla 2026-12-14)

India (junioralive/Indian-Medicine-Dataset, 253,968) aur Bangladesh
(WSAyan/medicinedb, 17,588) reference list CEO plan par owner manzoori se
software se hata di gayi hai — Pakistan mein available nahi theen, ghalat
brand ka khatra tha. Backup copy project ke
`hidden_files/backup-reference-catalogue-2026-12-14/` folder mein hai
(reference_medicines.csv.gz + purana manifest + cleanup se pehle wali
Pakistan CSV), taake zaroorat par wapas la sakain. Purani DB par app
khulte hi `reference_medicines` table drop ho jati hai; dukaan ka asal
data mehfooz rehta hai.

## Skipped lists (import nahi huin) aur wajah

- **ahmershahdev/zovita** (1,186 products, MIT repo) — data `dvago.pk` se scraped
  hai (catalog.json mein source likha hai); commercial site ke data ka haq nahi milta.
- **GabrielaY0rdanova/PharmaMarket_ETL** (21,708 Bangladesh, MIT badge) — source
  Kaggle Bangladesh scrape, data license wazeh nahi.
- **ahmedshahriar/bd-medicine-scraper** (21k+ Bangladesh) — MedEx scrape, license unclear.
- **UnknownEng/sasta-dawa-finder, muhammad-hassaan-naeem/dawai-finder,
  M-Abdullah79/Pakistan-Medicines-Dataset-and-ML, mahmoodaliofficial/pillora,
  bhattiasad99/drap-scraper, AmmarSAA/Pharmacy-POS** — koi license nahi, is liye
  data istemal nahi kiya (chahe Pakistan data hi kyun na ho).
- **MedInfoBase** (20,674 packs / 25,682 DRAP price records) — GitHub par nahi,
  apni website/terms hain; ijazat ke baghair copy nahi.
- **Commercial databases** (MediPOS 80k+, PharNix 27,841, MedSyncPro 33,290) —
  license khareedna parega, copy nahi ho sakti.
- **Kaggle Pakistan Medicines Dataset** — GitHub nahi, license confirm nahi.

## Asal mukammal Pakistan list ka rasta

DRAP registry mein ~130,000 registrations hain; GitHub par license-saaf mukammal
Pakistan list maujood nahi mili. Mukammal list ke liye: DRAP se ijazat, ya commercial
database license, ya dukaan ki apni stock list Excel/CSV import — ye sab se mehfooz hai.
