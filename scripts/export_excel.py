"""Export the data for the Power BI dashboard to one Excel file.

Every sheet (except "About") is an Excel Table with one header row, so Power BI can import
it directly. The queries are the ones in sql/analytics.sql, so the summary sheets give the
same numbers as the /stats endpoints.

Usage:
    python scripts/export_excel.py                       # writes exports/medclinic_dashboard_data.xlsx
    python scripts/export_excel.py --out /tmp/data.xlsx
"""
import argparse
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import psycopg
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # so "import app" works

from app.config import connection_kwargs  # noqa: E402
from app.queries import QUERIES  # noqa: E402
from app.timeutil import now_riyadh  # noqa: E402

FONT = "Arial"
TOP_PATIENTS = 10
FORMATS = {  # Excel number format for each column header
    "scheduled_at": "yyyy-mm-dd hh:mm", "booked_at": "yyyy-mm-dd hh:mm",
    "birth_date": "yyyy-mm-dd", "lead_days": "0.00",
    "avg_lead_days": "0.00", "no_show_rate_pct": "0.00",
}


class ExportError(Exception):
    """There is nothing to export."""


@dataclass
class Sheet:
    name: str          # sheet name (no spaces, so formulas never need quotes)
    table: str         # Excel Table name, shown in Power BI
    headers: list
    rows: list
    purpose: str       # one line for the About sheet


def plain(value):
    """Decimal (from SQL numeric) becomes float. Everything else is unchanged."""
    return float(value) if isinstance(value, Decimal) else value


def pick(rows, columns):
    """Build rows from SQL result dicts. columns: (header, source key or function)."""
    headers = [header for header, _ in columns]
    out = []
    for row in rows:
        out.append([plain(source(row) if callable(source) else row[source]) for _, source in columns])
    return headers, out


def query(conn, name, params=None):
    return conn.execute(QUERIES[name], params).fetchall()


def collect_sheets(conn) -> list[Sheet]:
    appointments = query(conn, "export_appointments")
    if not appointments:
        raise ExportError("There are no appointments in the database. Run scripts/load_data.py first.")

    sheets = []

    def add(name, table, rows, columns, purpose):
        headers, data = pick(rows, columns)
        sheets.append(Sheet(name, table, headers, data, purpose))

    keep = [(key, key) for key in appointments[0]]  # all columns, same names
    add("Appointments", "tblAppointments", appointments, keep,
        "Fact table: one row per appointment, with ready-made columns for charts.")
    clinics = query(conn, "export_clinics")
    add("Clinics", "tblClinics", clinics, [(k, k) for k in clinics[0]],
        "Dimension: one row per clinic. Link clinic_id to tblAppointments.")
    patients = query(conn, "export_patients")
    add("Patients", "tblPatients", patients, [(k, k) for k in patients[0]],
        "Dimension: one row per patient (no names or phone numbers). Link patient_id to tblAppointments.")

    add("NoShowByClinic", "tblNoShowByClinic", query(conn, "no_show_rate_by_clinic"), [
        ("clinic_id", lambda r: int(r["key"])), ("clinic_name", "label"),
        ("finished_appointments", "total"), ("no_shows", "no_shows"),
        ("no_show_rate_pct", "no_show_rate_pct"), ("rank", "rank")],
        "Same numbers as GET /stats/no-show-rate?group_by=clinic.")
    add("NoShowByWeekday", "tblNoShowByWeekday", query(conn, "no_show_rate_by_weekday"), [
        ("weekday_number", lambda r: int(r["key"])), ("weekday_name", "label"),
        ("finished_appointments", "total"), ("no_shows", "no_shows"),
        ("no_show_rate_pct", "no_show_rate_pct"), ("rank", "rank")],
        "Same numbers as GET /stats/no-show-rate?group_by=weekday (0 = Sunday).")
    add("NoShowByMonth", "tblNoShowByMonth", query(conn, "no_show_rate_by_month"), [
        ("month", "label"), ("finished_appointments", "total"), ("no_shows", "no_shows"),
        ("no_show_rate_pct", "no_show_rate_pct"), ("rank", "rank")],
        "Same numbers as GET /stats/no-show-rate?group_by=month.")
    add("TopNoShowPatients", "tblTopNoShowPatients",
        query(conn, "top_no_show_patients", {"limit": TOP_PATIENTS}), [
            ("rank", "rank"), ("patient_id", "patient_id"), ("full_name", "full_name"),
            ("city", "city"), ("no_shows", "no_shows")],
        f"Same as GET /stats/top-no-show-patients?limit={TOP_PATIENTS}.")
    add("LeadTime", "tblLeadTime", query(conn, "lead_time_by_status"), [
        ("status", "status"), ("appointments", "appointments"), ("avg_lead_days", "avg_lead_days")],
        "Same numbers as GET /stats/lead-time.")
    sms_rows = query(conn, "sms_effect")
    add("SmsEffect", "tblSmsEffect", sms_rows, [
        ("sms_reminder", lambda r: "With SMS" if r["sms_reminder"] else "Without SMS"),
        ("finished_appointments", "total"), ("no_shows", "no_shows"),
        ("no_show_rate_pct", "no_show_rate_pct")],
        "Same numbers as GET /stats/sms-effect.")
    return sheets


# --------------------------------------------------------------------------
# Writing the workbook
# --------------------------------------------------------------------------
def write_table(wb: Workbook, sheet: Sheet) -> None:
    ws = wb.create_sheet(sheet.name)
    ws.append(sheet.headers)
    for row in sheet.rows:
        ws.append(row)

    header_fill = PatternFill("solid", start_color="1F4E78")
    for cell in ws[1]:
        cell.font = Font(name=FONT, bold=True, color="FFFFFF")
        cell.fill = header_fill
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.font = Font(name=FONT, size=10)
            cell.number_format = FORMATS.get(sheet.headers[cell.column - 1], "General")

    for index, header in enumerate(sheet.headers, start=1):   # column widths
        longest = max([len(header)] + [len(str(row[index - 1])) for row in sheet.rows[:200]])
        ws.column_dimensions[get_column_letter(index)].width = min(longest + 3, 40)

    last_column = get_column_letter(len(sheet.headers))
    table = Table(displayName=sheet.table, ref=f"A1:{last_column}{len(sheet.rows) + 1}")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    ws.add_table(table)
    ws.freeze_panes = "A2"


def write_about(wb: Workbook, sheets: list[Sheet]) -> None:
    ws = wb.active
    ws.title = "About"
    lines = [
        ("MedClinic: data for the Power BI dashboard", "title"),
        (f"Created on {now_riyadh():%Y-%m-%d %H:%M} (Riyadh time) by scripts/export_excel.py. "
         "The data is synthetic (generated by scripts/generate_data.py).", None),
        ("", None),
        ("Sheets (each one is an Excel Table; import them from Power BI: Get data > Excel workbook)", "bold"),
    ]
    lines += [(f"{s.name}  |  table {s.table}  |  {len(s.rows)} rows  |  {s.purpose}", None) for s in sheets]
    lines += [
        ("", None),
        ("Definitions", "bold"),
        ("finished appointment = status completed or no_show. Scheduled (not happened yet) and "
         "cancelled appointments are not counted in the no-show rate.", None),
        ("no-show rate (%) = no_show / (completed + no_show) x 100. In Power BI: "
         "SUM(is_no_show) / SUM(is_finished).", None),
        ("lead_days = days between booked_at and scheduled_at.", None),
        ("weekday_number: 0 = Sunday ... 6 = Saturday. In Power BI, sort weekday_name by "
         "weekday_number.", None),
        ("age_at_visit is the age in years on the day of the visit. age_group: 0-12, 13-17, 18-34, "
         "35-49, 50-64, 65+.", None),
        ("", None),
        ("Notes", "bold"),
        ("All cells are values written by the export, not Excel formulas. Run the export again to "
         "refresh them, then use Refresh in Power BI.", None),
        ("The summary sheets use the same SQL as sql/analytics.sql, so they match the /stats "
         "endpoints.", None),
    ]
    for text, style in lines:
        ws.append([text])
        cell = ws.cell(row=ws.max_row, column=1)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        cell.font = Font(name=FONT, size=14 if style == "title" else 10, bold=style in ("title", "bold"))
    ws.column_dimensions["A"].width = 130


def build_workbook(conn):
    """Return (workbook, sheets). conn must return dict rows."""
    sheets = collect_sheets(conn)
    wb = Workbook()
    write_about(wb, sheets)
    for sheet in sheets:
        write_table(wb, sheet)
    return wb, sheets


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Export the dashboard data to Excel.")
    parser.add_argument("--out", type=Path, default=Path("exports") / "medclinic_dashboard_data.xlsx")
    args = parser.parse_args(argv)
    try:
        with psycopg.connect(**connection_kwargs(), row_factory=dict_row) as conn:
            wb, sheets = build_workbook(conn)
    except ExportError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except psycopg.errors.UndefinedTable:
        print("Error: the tables do not exist yet. Run scripts/load_data.py first.", file=sys.stderr)
        return 1
    except psycopg.OperationalError as error:
        print(f"Error: cannot connect to the database: {error}", file=sys.stderr)
        return 1

    args.out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(args.out)
    print(f"Saved {args.out}")
    for sheet in sheets:
        print(f"  {sheet.name:<20} table {sheet.table:<22} {len(sheet.rows):>5} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
