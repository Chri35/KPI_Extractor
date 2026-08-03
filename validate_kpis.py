"""
Deterministic KPI validation
============================
Second line of defence after `extract_kpis.py`: re-checks the generated
CSVs with plain pandas math — no LLM involved. An LLM can misread or
hallucinate a number; financial KPIs betray each other mathematically,
so inconsistencies surface here.

Checks per row:
    1. Did the LLM auditor itself reject the record?
    2. EBITDA - depreciation ≈ EBIT (5% tolerance)
    3. OCF - |capex| ≈ FCF (5% tolerance)
    4. Plausibility: EBITDA <= revenue, EBIT <= EBITDA

Flagged rows are written to a report for manual review.
"""

import os

import pandas as pd

CSV_PATH = os.path.join("output_csvs", "all_financial_kpis_master.csv")
REPORT_PATH = os.path.join("output_csvs", "validation_report.txt")

NUMERIC_COLS = [
    "revenue", "ebitda", "ebit", "profit_loss", "ocf", "capex",
    "fcf", "c_and_ce", "net_debt", "equity_ratio", "depreciation",
]


def validate_results() -> None:
    if not os.path.exists(CSV_PATH):
        print(f"ERROR: file {CSV_PATH} not found. Run extract_kpis.py first.")
        return

    df = pd.read_csv(CSV_PATH)
    print(f"Loaded {len(df)} records for validation...\n")

    # Safely convert all columns that should be numeric
    for col in NUMERIC_COLS:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    validation_flags = []

    for index, row in df.iterrows():
        company = row.get("company_name", f"Row {index}")
        quarter = row.get("quarter_year", "Unknown")
        identifier = f"{company} ({quarter})"

        flags = []

        # Check 1: did the LLM auditor wave the record through?
        if str(row.get("validation_passed", "")).lower() == "false":
            notes = row.get("validation_notes", "No reason given")
            flags.append(f"LLM auditor rejected: {notes}")

        # Check 2: mathematical integrity (EBITDA - depreciation = EBIT)
        if pd.notna(row["ebitda"]) and pd.notna(row["depreciation"]) and pd.notna(row["ebit"]):
            calculated_ebit = row["ebitda"] - abs(row["depreciation"])
            diff = abs(calculated_ebit - row["ebit"])
            # Accept up to 5% of EBITDA deviation (adjustments/rounding)
            threshold = abs(row["ebitda"] * 0.05) if row["ebitda"] != 0 else 5
            if diff > threshold:
                flags.append(
                    f"Math error: EBITDA ({row['ebitda']}) - depreciation "
                    f"({row['depreciation']}) = {calculated_ebit}, but EBIT is "
                    f"{row['ebit']} (diff: {diff:.2f})"
                )

        # Check 3: mathematical integrity (OCF - capex = FCF)
        if pd.notna(row["ocf"]) and pd.notna(row["capex"]) and pd.notna(row["fcf"]):
            # Some companies report capex negative, others positive; use abs()
            calculated_fcf = row["ocf"] - abs(row["capex"])
            diff = abs(calculated_fcf - row["fcf"])
            threshold = abs(row["ocf"] * 0.05) if row["ocf"] != 0 else 5
            if diff > threshold:
                flags.append(
                    f"Math error: OCF ({row['ocf']}) - capex ({row['capex']}) "
                    f"= {calculated_fcf}, but FCF is {row['fcf']} (diff: {diff:.2f})"
                )

        # Check 4: plausibility (hierarchy of measures)
        if pd.notna(row["revenue"]) and pd.notna(row["ebitda"]):
            if row["ebitda"] > row["revenue"]:
                flags.append(
                    f"Implausible: EBITDA ({row['ebitda']}) is greater than revenue ({row['revenue']})."
                )

        if pd.notna(row["ebitda"]) and pd.notna(row["ebit"]):
            if row["ebit"] > row["ebitda"]:
                flags.append(
                    f"Implausible: EBIT ({row['ebit']}) is greater than EBITDA ({row['ebitda']})."
                )

        if flags:
            validation_flags.append({"company": identifier, "errors": flags})

    # Report output
    report_lines = []
    if not validation_flags:
        success_msg = "PASSED: all records passed the deterministic checks."
        print(success_msg)
        report_lines.append(success_msg)
    else:
        warn_msg = "WARNING: the following records require manual review:\n"
        print(warn_msg)
        report_lines.append(warn_msg)
        for item in validation_flags:
            company_header = f"--- {item['company']} ---"
            print(company_header)
            report_lines.append(company_header)
            for error in item["errors"]:
                error_line = f"  FAIL: {error}"
                print(error_line)
                report_lines.append(error_line)
            print()
            report_lines.append("")

    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(report_lines))
    print(f"Detailed report saved to '{REPORT_PATH}'.")


if __name__ == "__main__":
    validate_results()
