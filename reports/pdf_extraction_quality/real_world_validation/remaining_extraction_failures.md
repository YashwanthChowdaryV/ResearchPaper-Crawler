# Remaining Extraction Failures & Root Causes

## 1. Document-Type / Non-Article PDFs (Expected Limitations)
- `RW_001` (`00fbd5f3`): 1-page South Sudan Medical Journal letter/response signed at the bottom (no standard byline block). Email `eluzaihakim@doctors.org.uk` recovered honestly as unassigned.
- `RW_007` (`23c95ed2`): Scanned Google Forms web survey (`1/17`), not a research paper.
- `RW_014` (`101bbc75`): 210-page full journal issue PDF (AEN); page 1 is a Table of Contents of 11 articles.
- `RW_061` (`05d4b208`): Journal of Neuroeducation cover/index sheet.
- `RW_091` (`e06abd76`): NHS PowerPoint patient leaflet (`support@camdiab.com` cleanly flagged editorial).

## 2. Script / OCR Model Gaps
- `RW_005` (`0dc03368`) & `RW_008` (`2cd9de2d`): PUA-encoded Cyrillic PDFs; RapidOCR's default model lacks a Cyrillic dictionary.
- `RW_051` (`02420b93`): Arabic RTL presentation-form PDF requiring bidi visual reordering and Arabic-aware name extraction.

## 3. Specific Remaining Layout / Matching Bugs (Actionable Backlog)
- **`RW_012` (`498e4ee6`, Psicoespacios `MIXED`):** Extracted Spanish subtitle fragment `'Universitaria de Envigado'` as a fake author and assigned `blancamiriam@gmail.com` to it instead of the all-caps author block (`ÁLVARO RAMÍREZ BOTERO`, `JUAN PABLO RESTREPO URIBE`, `BLANCA MIRIAM VALENCIA ECHAVARRÍA`). Cause: `is_bold`/font-size of all-caps 7.6pt author block fell below the 16pt English subtitle.
- **`RW_037` (`03e2fddc`, Russian OJS):** `_split_byline_text('Скрябин В.Ю.')` passes in isolation, yet layout extraction skipped line 6 (`Скрябин В.Ю.`) — likely `font_size` / `x_min` interaction below the long Cyrillic title.
- **`RW_087` (`31762d78`, Helda repository cover):** Publisher line `'BioMed Central'` was extracted as a fake author (and assigned `mikko.honkasalo@nurmijarvi.fi`). Adding publisher-line guard (`biomed central`, `springer science`) + trailing `(Tintti)` nickname handling will resolve this cleanly.
- **`RW_095` (`3cb4c589`, Brown Hospital Medicine):** Extracted all 3 authors correctly but placed **`Huda Salih` 3rd instead of 1st** (true order: `Huda Salih, Soufiane Bengelloun Zahr, John Hix`) because of superscript vertical offset splitting line 4.
- **`RW_099` (`563c58cf`, Brown Hospital Medicine):** Recovered 8/9 authors; wrapped name `'Gabriel\nSalk'` split across two lines dropped `Gabriel Salk`.
- **`RW_083` (`bd89ea7e`, Research Square):** 7/9 authors recovered; first two authors (`liu ning`, `wu lanlan`) are **lowercase** in the source PDF.
- **`RW_070` (`2fa39fc2`, MDPI Medicina):** 3/3 authors and 2/3 emails matched; `mustafaayidil@hotmail.com (M.A.)` remained unassigned because initials-in-parentheses matching missed 2-letter `(M.A.)`.
- **`RW_078` (`98838d87`, MDPI Medical Sciences):** 8/8 authors and 6/8 emails matched; 2 single-author affiliation lines without parenthesized initials (`ikerimova1@amu.edu.az`, `kondybayeva.a@kaznmu.kz`) remained unassigned.
- **`RW_006` (`167207d3`, Spanish OCR):** Author exact (`Ernesto COY FERRER`), but uniform synthetic OCR font size picked journal masthead `'Apuntes de Psicología'` instead of the title.
- **`RW_080` (`a50ae6ef`, Arq Neuropsiquiatr Theses excerpt):** Page 1 begins mid-word (`dex. Evaluation...`) with no standard article title header; rejected cleanly as `None` rather than emitting corrupt text.
