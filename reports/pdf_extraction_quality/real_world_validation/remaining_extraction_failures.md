# Remaining Extraction Failures & Status Reconciliation

## 1. Previously Listed Phase-1/Phase-2 Targets — All 10 Fixed & Verified

| Case | Issue | Final Status | Verified Result |
|---|---|---|---|
| `RW_012` | All-caps author block & wrong email | **FIXED** | `3/3` authors (`ÁLVARO RAMÍREZ BOTERO`, `JUAN PABLO RESTREPO URIBE`, `BLANCA MIRIAM VALENCIA ECHAVARRÍA`), `3/3` emails, `0` unassigned |
| `RW_037` | Missing Cyrillic author `Скрябин В.Ю.` | **FIXED** | `1/1` (`Скрябин В.Ю.`) + `sardonios@yandex.ru`, `0` unassigned |
| `RW_087` | `BioMed Central` false author + email | **FIXED** | `5/5` real authors (`Mikko Honkasalo..Outi Elonheimo`) + `mikko.honkasalo@nurmijarvi.fi`, `0` unassigned |
| `RW_095` | Wrong author order (`Huda Salih` 3rd) | **FIXED** | `3/3` **exact order** (`Huda Salih`, `Soufiane Bengelloun Zahr`, `John Hix`) + `1/1` email |
| `RW_099` | Missing wrapped `Gabriel Salk` | **FIXED** | `9/9` **exact order** (incl. `Gabriel Salk`) + `1/1` email |
| `RW_083` | Missing lowercase `liu ning`, `wu lanlan` | **FIXED** | `9/9` **exact order** + `2/2` emails |
| `RW_070` | Unassigned `(M.A.)` email | **FIXED** | `3/3` authors + `3/3` emails (`Mustafa Ay=mustafaayidil@hotmail.com`) |
| `RW_078` | 2 unassigned emails without parens | **FIXED** | `8/8` authors + `8/8` emails (`ikerimova1@`, `kondybayeva.a@`), `0` unassigned |
| `RW_105` | 2 missing authors + `lmunthali@mlw.mw` | **FIXED** | `17/17` **exact order** + both emails attached to `Laura Munthali`, `0` unassigned |
| `RW_002` | Bulgarian Cyrillic `доц. д-р` author + email | **FIXED** | `1/1` (`Николай Иванов Минковски`) + `nminkovski@ltu.bg`, `0` unassigned |
| `RW_006` | OCR masthead picked instead of title | **FIXED** | Exact title `'Notas sobre la delincuencia de menores y el papel del psicólogo'` + `['Ernesto COY FERRER']` (`PDF_OCR`) |

## 2. Still-Unresolved Honest Limitations

- **PUA-encoded Cyrillic scanned PDFs (`RW_005`, `RW_008`):** RapidOCR's bundled `PP-OCRv6_rec_small.onnx` lacks a Cyrillic dictionary. Candidate model `cyrillic_PP-OCRv5_rec_mobile.onnx` is defined in `rapidocr/default_models.yaml` but is not installed locally offline.
- **Arabic RTL presentation-form PDF (`RW_051`):** Requires visual bidi reordering and an Arabic OCR/recognition model (`arabic_PP-OCRv5_rec_mobile.onnx`).
- **Non-article / atypical documents (`RW_001` signed letter, `RW_007` scanned Google Forms survey, `RW_014` 210-page journal issue TOC, `RW_061` cover/index sheet, `RW_080` mid-word thesis excerpt, `RW_091` NHS patient leaflet):** Correctly not fabricated into single-article records; editorial email `support@camdiab.com` flagged cleanly.
- **`RW_089` Helda truncated cover:** Cover sheet lists only 5 of 12 authors followed by `...`; the remaining 7 authors and `seppo.ylaherttuala@uef.fi` appear only in the citation/article body.
