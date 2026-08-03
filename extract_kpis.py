"""
Financial KPI Extractor
=======================
Extracts 11 financial KPIs from quarterly report PDFs using a two-agent
CrewAI pipeline and writes the results to CSV.

Pipeline:
    PDF -> pdfplumber (text)
        -> Extractor agent (LLM): pulls the KPIs from tables and prose
        -> Auditor agent (LLM): cross-checks the numbers mathematically
        -> Pydantic-validated result -> CSV (one per company + master file)

Run `validate_kpis.py` afterwards for a deterministic, LLM-free sanity
check of the generated CSVs.
"""

import csv
import glob
import os
import re
import sys
from typing import List, Optional

import pdfplumber
from crewai import LLM, Agent, Crew, Process, Task
from dotenv import load_dotenv
from pydantic import BaseModel, Field

# ------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------
load_dotenv()

if not os.environ.get("GOOGLE_API_KEY"):
    sys.exit(
        "ERROR: GOOGLE_API_KEY is not set. "
        "Copy .env.example to .env and add your API key."
    )

PDF_FOLDER = "pdfs"          # drop quarterly report PDFs here
OUTPUT_FOLDER = "output_csvs"  # generated CSVs land here

llm = LLM(
    model="gemini/gemini-2.5-flash",
    temperature=0.0,  # temperature 0 for deterministic, precise extraction
    api_key=os.environ["GOOGLE_API_KEY"],
)


# ------------------------------------------------------------------
# Pydantic schema
# ------------------------------------------------------------------
class FinancialKPI(BaseModel):
    """Schema for the extracted KPIs plus fields needed for the audit step."""

    company_name: str = Field(..., description="Company name (e.g. Example AG)")
    quarter_year: str = Field(..., description="Quarter and year (e.g. Q3 2025)")

    # The 11 target KPIs
    revenue: Optional[float] = Field(None, description="Revenue / Sales / Net Sales / Turnover")
    ebitda: Optional[float] = Field(None, description="EBITDA / operating profit before D&A")
    ebit: Optional[float] = Field(None, description="EBIT / Operating profit / Operating income")
    profit_loss: Optional[float] = Field(None, description="Profit or loss / Net income")
    ocf: Optional[float] = Field(None, description="Operating cash flow")
    capex: Optional[float] = Field(None, description="Capital expenditure")
    fcf: Optional[float] = Field(None, description="Free cash flow")
    c_and_ce: Optional[float] = Field(None, description="Cash & cash equivalents")
    net_debt: Optional[float] = Field(None, description="Net debt / Net financial debt")
    equity_ratio: Optional[float] = Field(None, description="Equity ratio in % (e.g. 25.5)")

    # Needed by the auditor for the mathematical cross-check
    depreciation: Optional[float] = Field(None, description="Depreciation & amortization")

    # Audit outputs
    validation_passed: bool = Field(False, description="Did the auditor's math check pass?")
    validation_notes: str = Field("", description="Auditor notes (why accepted/rejected)")


# ------------------------------------------------------------------
# Agents
# ------------------------------------------------------------------
financial_extractor = Agent(
    role="Financial_Extractor",
    goal="Extract 11 specific financial KPIs from quarterly reports with precision.",
    backstory=(
        "You are a senior financial analyst specialised in reading quarterly "
        "reports. Your strength is understanding complex tables and prose in "
        "financial filings. You pay close attention to the difference between "
        "continuing and discontinued operations and always extract figures for "
        "the group / continuing operations unless stated otherwise."
    ),
    verbose=True,
    allow_delegation=False,
    llm=llm,
)

financial_auditor = Agent(
    role="Financial_Auditor",
    goal="Validate the extracted financial data mathematically, strictly and without compromise.",
    backstory=(
        "You are an extremely sceptical auditor. You trust no number before "
        "you have recalculated it. Rule 1: OCF minus capex (or plus capex if "
        "reported as negative) must approximately equal FCF. Rule 2: EBITDA "
        "minus depreciation must equal EBIT. Tolerance for rounding is 1-2 "
        "units. If a check fails, reject the report and set "
        "validation_passed to False."
    ),
    verbose=True,
    allow_delegation=False,
    llm=llm,
)


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------
def extract_text_from_pdf(pdf_path: str) -> str:
    """Extract the full text of a PDF document."""
    text = ""
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    text += page_text + "\n"
    except Exception as e:
        print(f"Error reading {pdf_path}: {e}")
    return text


# ------------------------------------------------------------------
# Main pipeline
# ------------------------------------------------------------------
def process_reports() -> None:
    if not os.path.exists(PDF_FOLDER):
        os.makedirs(PDF_FOLDER)
        print(f"Created folder '{PDF_FOLDER}'. Place your report PDFs there and rerun.")
        return

    pdf_files = glob.glob(os.path.join(PDF_FOLDER, "*.pdf"))
    if not pdf_files:
        print(f"No PDFs found in '{PDF_FOLDER}'.")
        return

    os.makedirs(OUTPUT_FOLDER, exist_ok=True)

    all_results: List[dict] = []

    for pdf_path in pdf_files:
        print(f"\n--- Processing: {pdf_path} ---")
        report_text = extract_text_from_pdf(pdf_path)

        if not report_text.strip():
            print("Could not extract any text. Skipping file.")
            continue

        # Task 1: extraction
        extract_task = Task(
            description=(
                "Analyse the following quarterly report text. Pay special "
                "attention to performance tables, the income statement (P&L), "
                "cash flow statements and the balance sheet.\n\n"
                "Extract the following information and financial KPIs. Note "
                "that reports often use synonyms:\n"
                "- Company name (company_name)\n"
                "- Reporting quarter and year (quarter_year, e.g. Q3 2025)\n"
                "- Revenue (Revenue / Sales / Net Sales / Turnover)\n"
                "- EBITDA (EBITDA / operating profit before D&A / adjusted EBITDA)\n"
                "- EBIT (EBIT / Operating profit / Operating income / Operating result / adjusted EBIT)\n"
                "- Profit/loss (Profit/loss / Net income / Net profit / Consolidated net income)\n"
                "- OCF (Operating cash flow / Cash flow from operating activities)\n"
                "- Capex (Capital expenditure / Investments in property, plant and equipment / "
                "Additions to property, plant and equipment)\n"
                "- FCF (Free cash flow)\n"
                "- C&CE (Cash & cash equivalents / Liquid funds)\n"
                "- Net debt (Net debt / Net financial debt / Net interest-bearing debt)\n"
                "- Equity ratio -> IMPORTANT: extract as a plain percentage value (e.g. 25.5 for 25.5%)\n"
                "- Depreciation (Depreciation & amortization)\n"
                "Strictly distinguish between continuing and discontinued operations!\n\n"
                "CRITICAL EXTRACTION RULES:\n"
                "1. PERIOD: Always take the values for the current reporting "
                "period (current quarter / YTD); ignore prior-year figures.\n"
                "2. ADJUSTMENTS: If a company reports both 'reported' and "
                "'adjusted' figures, prefer the adjusted KPIs as they better "
                "reflect operating performance.\n"
                "3. UNITS: Watch the table headers closely (e.g. 'in EUR "
                "millions'). All numbers must be consistent.\n"
                "IMPORTANT: Format all extracted numbers as plain floats in US "
                "format (e.g. 1234.56 or -450.0). Remove all thousands "
                "separators and currency symbols.\n\n"
                f"Report text:\n{report_text}"
            ),
            expected_output="A JSON object with all extracted values, ready for review.",
            agent=financial_extractor,
        )

        # Task 2: validation with Pydantic output
        audit_task = Task(
            description=(
                "Take the JSON data extracted by the Financial_Extractor and "
                "verify it mathematically:\n"
                "1. Does OCF minus capex approximately equal FCF?\n"
                "2. Does EBITDA minus depreciation equal EBIT?\n"
                "If a rule is massively violated (> 2 million/units difference), "
                "set 'validation_passed' to false and explain the issue in "
                "'validation_notes'. If the data is consistent, set "
                "'validation_passed' to true."
            ),
            expected_output="The validated financial data matching the FinancialKPI schema.",
            agent=financial_auditor,
            output_pydantic=FinancialKPI,
        )

        crew = Crew(
            agents=[financial_extractor, financial_auditor],
            tasks=[extract_task, audit_task],
            process=Process.sequential,
        )

        try:
            result = crew.kickoff()
        except Exception as e:
            print(f"API execution failed for {pdf_path}: {e}")
            continue

        if result.pydantic:
            data = result.pydantic.model_dump()
            all_results.append(data)

            # Sanitise company name and quarter for use in file names
            company_safe = re.sub(r"[^A-Za-z0-9_]", "", data.get("company_name", "Unknown_Company").replace(" ", "_"))
            quarter_safe = re.sub(r"[^A-Za-z0-9_]", "", data.get("quarter_year", "Unknown_Quarter").replace(" ", "_"))
            individual_csv = os.path.join(OUTPUT_FOLDER, f"{company_safe}_{quarter_safe}_kpis.csv")

            with open(individual_csv, mode="w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=FinancialKPI.model_fields.keys())
                writer.writeheader()
                writer.writerow(data)
            print(f"Results for {data.get('company_name')} saved to '{individual_csv}'.")
        else:
            print("Error: result could not be converted to the Pydantic model.")

    # Export all results into one master CSV
    if all_results:
        master_csv = os.path.join(OUTPUT_FOLDER, "all_financial_kpis_master.csv")
        with open(master_csv, mode="w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FinancialKPI.model_fields.keys())
            writer.writeheader()
            writer.writerows(all_results)
        print(f"\nAll reports processed. Combined data saved to '{master_csv}'.")


if __name__ == "__main__":
    process_reports()
