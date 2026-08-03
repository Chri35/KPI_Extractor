# Financial KPI Extractor — AI extraction with a built-in audit

Extracts 11 financial KPIs (revenue, EBITDA, EBIT, FCF, net debt, …) from
quarterly report PDFs and writes them to clean CSVs — replacing a process
that is usually done by hand: reading reports, hunting numbers across
tables, and copy-pasting them into spreadsheets.

The core idea: **let AI extract, but never trust it blindly.** Every number
passes through two independent layers of validation.

> **Note:** the project itself is completed — the scripts in this repo
> are an intermediate development snapshot of the pipeline, published to
> show the approach and how it evolved.

## Architecture

```
PDF report
   │  pdfplumber (text extraction)
   ▼
Extractor agent (Gemini via CrewAI)
   │  pulls 11 KPIs from tables & prose, handles synonyms,
   │  adjusted vs. reported figures, continuing vs. discontinued ops
   ▼
Auditor agent (LLM)
   │  cross-checks: OCF − capex ≈ FCF, EBITDA − D&A ≈ EBIT
   ▼
Pydantic schema  →  CSV per company + master CSV
   │
   ▼
validate_kpis.py (no LLM — plain pandas math)
      re-verifies the same identities deterministically and flags
      anything implausible (e.g. EBITDA > revenue) for manual review
```

Financial KPIs betray each other mathematically — if the model misreads a
single number, the identities stop adding up and the record gets flagged.

## Quick start

```bash
git clone https://github.com/Chri35/KPI_Extractor.git
cd KPI_Extractor
pip install -r requirements.txt

cp .env.example .env        # then add your Google AI Studio API key

# Drop one or more quarterly report PDFs into pdfs/, e.g. a public
# investor-relations report (OMV, Erste Group, BMW, ...)

python extract_kpis.py      # extraction + LLM audit  → output_csvs/
python validate_kpis.py     # deterministic math check → validation_report.txt
```

## Example output

Real run on the Lenzing Group Q1 2026 interim report
(`output_csvs/all_financial_kpis_master.csv`, values in EUR millions):

| company_name | quarter_year | revenue | ebitda | ebit | ocf | capex | fcf | net_debt | equity_ratio | validation_passed |
|---|---|---|---|---|---|---|---|---|---|---|
| LENZING GROUP | Q1 2026 | 615.7 | 116.3 | 40.1 | 94.6 | 28.4 | 33.8 | 1592.9 | 29.9 | false |

Note that the audit did its job here: EBITDA − D&A ≈ EBIT passes
(116.3 − 76.5 ≈ 40.1), but OCF − capex (66.2) does not match the
reported FCF (33.8), so the record is flagged for manual review instead
of being silently accepted — Lenzing's FCF definition includes further
items (e.g. lease repayments), which is exactly the kind of
definitional mismatch a human should look at.

## Why two validation layers?

An LLM can misread a table or hallucinate a figure. The auditor agent
catches most of it, but it is still an LLM judging an LLM. The second
layer (`validate_kpis.py`) is pure arithmetic — pandas, no API calls —
and acts as the final, deterministic gate before anyone uses the data.

## What I'd do differently

- **Rework the validation logic**: the current audit rules flag almost
  every report. Companies define KPIs like free cash flow differently
  (lease repayments, interest, adjustments), so the strict identities
  OCF − capex ≈ FCF and EBITDA − D&A ≈ EBIT rarely hold exactly. I would
  make the checks definition-aware — per-company KPI mappings and
  calibrated tolerances — so the audit separates real extraction errors
  from mere definitional differences instead of flagging both.
- **PDF report as output**: instead of raw CSVs, generate a formatted
  PDF report per company that presents the extracted KPIs as a clean
  table, ready to share with stakeholders.
