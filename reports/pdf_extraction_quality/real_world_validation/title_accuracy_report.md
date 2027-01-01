# Title Accuracy Report — Final Targeted Real-World Validation

## Verified Ground-Truth Title Metrics

- **Verified Native/Mixed PDFs (n=28):**
  - Baseline (`7c64168`): P=0.852, R=0.821, F1=0.836 (exact=20, near=3, partial=2, wrong=2, missing=1)
  - Previous (`9095c5f`): P=1.000, R=1.000, F1=1.000 (exact=27, near=1, partial=0, wrong=0, missing=0)
  - **Final (HEAD):** **P=1.000, R=1.000, F1=1.000** (exact=27, near=1, partial=0, wrong=0, missing=0)
- **Verified Image-Based OCR PDF (`RW_006`, n=1):**
  - Previous (`9095c5f`): P=0.000, R=0.000, F1=0.000 *(picked journal masthead `'Apuntes de Psicología'`)*
  - **Final (HEAD):** **P=1.000, R=1.000, F1=1.000** *(`'Notas sobre la delincuencia de menores y el papel del psicólogo'`, exact via `ocr_page_with_layout` bounding-box height!)*

## Observed Coverage Across All 112 Real PDFs (Reconciled from CSV)

| Group | N | `7c64168` | `9095c5f` | Final |
|---|---:|---:|---:|---:|
| `PATTERN_1_OJS` | 20 | 20 | 20 | 20 |
| `PATTERN_2_PUBLISHER` | 10 | 10 | 10 | 10 |
| `PATTERN_3_CUSTOM_ARCHIVE` | 20 | 20 | 20 | 20 |
| `PATTERN_4_MEDICAL_REPOSITORY` | 20 | 20 | 19 | 19 |
| `PATTERN_5_API_INDEX` | 10 | 10 | 10 | 10 |
| `PATTERN_6_JAVASCRIPT` | 20 | 19 | 20 | 20 |
| `REAL_IMAGE_BASED` | 4 | 2 | 1 | 4 |
| `REAL_MIXED` | 8 | 7 | 7 | 7 |
| **TOTAL** | **112** | **108** | **107** | **110** |

## Per-Document Verified Title Audit

| Case | Pattern | Type | Status | Sim | Ground Truth | Extracted |
|---|---|---|---|---:|---|---|
| RW_002 | `PATTERN_3_CUSTOM_ARCHIVE` | `TEXT_BASED` | **EXACT** | 1.000 | КЛИМАТИЧНИ И ЕКОЛОГИЧНИ ПРЕДИЗВИКАТЕЛСТВА ПРЕД ЧОВЕЧЕСТВОТО | КЛИМАТИЧНИ И ЕКОЛОГИЧНИ ПРЕДИЗВИКАТЕЛСТВА ПРЕД ЧОВЕЧЕСТВОТО |
| RW_003 | `PATTERN_6_JAVASCRIPT` | `TEXT_BASED` | **EXACT** | 1.000 | Editorial Notice for KDM2A promotes lung tumorigenesis by epigenetically enhanci | Editorial Notice for KDM2A promotes lung tumorigenesis by epigenetically enhanci |
| RW_004 | `PATTERN_4_MEDICAL_REPOSITORY` | `MIXED` | **EXACT** | 1.000 | Long-term clinical and patient-reported outcomes after multicomponent interventi | Long-term clinical and patient-reported outcomes after multicomponent interventi |
| RW_006 | `REAL_IMAGE_BASED` | `IMAGE_BASED` | **EXACT** | 1.000 | Notas sobre la delincuencia de menores y el papel del psicólogo | Notas sobre la delincuencia de menores y el papel del psicólogo |
| RW_009 | `REAL_MIXED` | `MIXED` | **EXACT** | 1.000 | Depresión y calidad de vida en mujeres en etapa prenatal y postnatal en Cuenca-E | Depresión y calidad de vida en mujeres en etapa prenatal y postnatal en Cuenca-E |
| RW_012 | `REAL_MIXED` | `MIXED` | **EXACT** | 1.000 | Caracterización del uso de las herramientas de inteligencia artificial generativ | Caracterización del uso de las herramientas de inteligencia artificial generativ |
| RW_019 | `PATTERN_2_PUBLISHER` | `TEXT_BASED` | **EXACT** | 1.000 | Challenges and Opportunities in Preventing Cardiovascular Disease Within the Bui | Challenges and Opportunities in Preventing Cardiovascular Disease Within the Bui |
| RW_020 | `PATTERN_2_PUBLISHER` | `TEXT_BASED` | **EXACT** | 1.000 | Particle Number vs. Cholesterol Mass: The Emerging Role of ApoB in Refining Card | Particle Number vs. Cholesterol Mass: The Emerging Role of ApoB in Refining Card |
| RW_021 | `PATTERN_2_PUBLISHER` | `TEXT_BASED` | **EXACT** | 1.000 | Modelled Substitution of Meat with Dairy Products and Cardiometabolic Risk: A Mi | Modelled Substitution of Meat with Dairy Products and Cardiometabolic Risk: A Mi |
| RW_022 | `PATTERN_2_PUBLISHER` | `TEXT_BASED` | **EXACT** | 1.000 | Estimating the True Prevalence of Diabetes in Patients with Stroke | Estimating the True Prevalence of Diabetes in Patients with Stroke |
| RW_028 | `PATTERN_1_OJS` | `TEXT_BASED` | **EXACT** | 1.000 | Psi-Programmes of the Human Psyche: Key Aspects | Psi-Programmes of the Human Psyche: Key Aspects |
| RW_030 | `PATTERN_1_OJS` | `TEXT_BASED` | **EXACT** | 1.000 | AVANCES DE LA FISIOTERAPIA EN SALUD MENTAL: UN MARCO PARA LA ATENCIÓN INTEGRAL | AVANCES DE LA FISIOTERAPIA EN SALUD MENTAL: UN MARCO PARA LA ATENCIÓN INTEGRAL |
| RW_037 | `PATTERN_1_OJS` | `TEXT_BASED` | **EXACT** | 1.000 | «Клуб 27» как системный феномен: качественное исследование факторов риска в биог | «Клуб 27» как системный феномен: качественное исследование факторов риска в биог |
| RW_047 | `PATTERN_3_CUSTOM_ARCHIVE` | `TEXT_BASED` | **EXACT** | 1.000 | Impacto de la intervención en un Hospital de Día de Salud Mental sobre el uso po | Impacto de la intervención en un Hospital de Día de Salud Mental sobre el uso po |
| RW_048 | `PATTERN_3_CUSTOM_ARCHIVE` | `TEXT_BASED` | **EXACT** | 1.000 | THE GROWTH OF CHILDREN WITH CONGENITAL HYPOTHYROIDISM: THE IMPORTANCE OF CONGENI | THE GROWTH OF CHILDREN WITH CONGENITAL HYPOTHYROIDISM: THE IMPORTANCE OF CONGENI |
| RW_070 | `PATTERN_4_MEDICAL_REPOSITORY` | `TEXT_BASED` | **EXACT** | 1.000 | Discordance Between CO2 - and pH-Based Apnea Test Criteria for Brain Death: The  | Discordance Between CO2 - and pH-Based Apnea Test Criteria for Brain Death: The  |
| RW_071 | `PATTERN_4_MEDICAL_REPOSITORY` | `MIXED` | **EXACT** | 1.000 | Association between sarcopenic obesity and glycemia among older Zhuang adults in | Association between sarcopenic obesity and glycemia among older Zhuang adults in |
| RW_073 | `PATTERN_4_MEDICAL_REPOSITORY` | `TEXT_BASED` | **EXACT** | 1.000 | Advancing methylation-based brain tumor classification through Nanopore sequenci | Advancing methylation-based brain tumor classification through Nanopore sequenci |
| RW_078 | `PATTERN_4_MEDICAL_REPOSITORY` | `TEXT_BASED` | **EXACT** | 1.000 | Changes in Statistical Reporting and Interpretation in Clinical Neurology Journa | Changes in Statistical Reporting and Interpretation in Clinical Neurology Journa |
| RW_083 | `PATTERN_4_MEDICAL_REPOSITORY` | `MIXED` | **NEAR_EXACT** | 0.997 | Association of the Gamma-Glutamyl Transferase-to-High-Density Lipoprotein Choles | Association of the Gamma-Glutamyl Transferase-to-High-Density Lipoprotein Choles |
| RW_087 | `PATTERN_5_API_INDEX` | `TEXT_BASED` | **EXACT** | 1.000 | A comparative study of two various models of organising diabetes follow-up in pu | A comparative study of two various models of organising diabetes follow-up in pu |
| RW_088 | `PATTERN_5_API_INDEX` | `TEXT_BASED` | **EXACT** | 1.000 | Algorithm and Related Application for Smart Wearable Devices to Reduce the Risk  | Algorithm and Related Application for Smart Wearable Devices to Reduce the Risk  |
| RW_089 | `PATTERN_5_API_INDEX` | `TEXT_BASED` | **EXACT** | 1.000 | Lentivirus vector-mediated genetic manipulation of oncogenic pathways induces tu | Lentivirus vector-mediated genetic manipulation of oncogenic pathways induces tu |
| RW_093 | `PATTERN_5_API_INDEX` | `TEXT_BASED` | **EXACT** | 1.000 | Association of diabetes type and chronic diabetes complications with early exit  | Association of diabetes type and chronic diabetes complications with early exit  |
| RW_095 | `PATTERN_6_JAVASCRIPT` | `TEXT_BASED` | **EXACT** | 1.000 | Chylous Ascites Following Peritoneal Dialysis Catheter Placement: A Case Report | Chylous Ascites Following Peritoneal Dialysis Catheter Placement: A Case Report |
| RW_099 | `PATTERN_6_JAVASCRIPT` | `TEXT_BASED` | **EXACT** | 1.000 | Immunobiology and Immune-Related Toxicities of Cancer Immunotherapy: Organ-Speci | Immunobiology and Immune-Related Toxicities of Cancer Immunotherapy: Organ-Speci |
| RW_100 | `PATTERN_6_JAVASCRIPT` | `TEXT_BASED` | **EXACT** | 1.000 | Identifying Minimum Threshold Level of Trial Crossover Rates Yielding Nonsignifi | Identifying Minimum Threshold Level of Trial Crossover Rates Yielding Nonsignifi |
| RW_105 | `PATTERN_6_JAVASCRIPT` | `TEXT_BASED` | **EXACT** | 1.000 | Characterizing effects of air quality in maternal, newborn and child health (CHE | Characterizing effects of air quality in maternal, newborn and child health (CHE |
| RW_112 | `PATTERN_6_JAVASCRIPT` | `TEXT_BASED` | **EXACT** | 1.000 | Reconsidering blood refusal: Implications of updated Jehovah’s Witness acceptanc | Reconsidering blood refusal: Implications of updated Jehovah’s Witness acceptanc |
