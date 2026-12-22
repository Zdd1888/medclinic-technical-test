import export_excel
import pytest
from openpyxl import load_workbook

SHEETS = ["About", "Appointments", "Clinics", "Patients", "NoShowByClinic", "NoShowByWeekday",
          "NoShowByMonth", "TopNoShowPatients", "LeadTime", "SmsEffect"]


def column(ws, header):
    """All values of the column with this header."""
    names = [cell.value for cell in ws[1]]
    index = names.index(header)
    return [row[index] for row in ws.iter_rows(min_row=2, values_only=True)]


def test_workbook_has_the_sheets_and_an_excel_table_on_each_data_sheet(loaded_data, dict_conn):
    wb, _ = export_excel.build_workbook(dict_conn)

    assert wb.sheetnames == SHEETS
    for ws in wb.worksheets[1:]:                       # every sheet except About
        assert len(ws.tables) == 1
        table = next(iter(ws.tables.values()))
        assert table.ref.endswith(str(ws.max_row))     # the table covers all the rows
        headers = [cell.value for cell in ws[1]]
        assert all(headers) and len(set(headers)) == len(headers)


def test_row_counts_match_the_database(loaded_data, db, dict_conn):
    wb, _ = export_excel.build_workbook(dict_conn)
    for sheet, table in (("Appointments", "appointments"), ("Clinics", "clinics"), ("Patients", "patients")):
        expected = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        assert wb[sheet].max_row - 1 == expected


def test_patients_sheet_has_no_names_or_phone_numbers(loaded_data, dict_conn):
    wb, _ = export_excel.build_workbook(dict_conn)
    assert [cell.value for cell in wb["Patients"][1]] == ["patient_id", "gender", "birth_date", "city"]


def test_summary_sheets_give_the_same_numbers_as_the_stats_endpoints(loaded_data, dict_conn, client):
    wb, _ = export_excel.build_workbook(dict_conn)

    api = client.get("/stats/sms-effect").json()
    sms = wb["SmsEffect"]
    rates = dict(zip(column(sms, "sms_reminder"), column(sms, "no_show_rate_pct"), strict=True))
    assert rates == {"With SMS": api["with_sms"]["no_show_rate_pct"],
                     "Without SMS": api["without_sms"]["no_show_rate_pct"]}

    clinics = client.get("/stats/no-show-rate", params={"group_by": "clinic"}).json()["items"]
    sheet = wb["NoShowByClinic"]
    assert column(sheet, "clinic_name") == [item["label"] for item in clinics]
    assert column(sheet, "no_show_rate_pct") == [item["no_show_rate_pct"] for item in clinics]


def test_fact_table_flags_add_up_to_the_stats(loaded_data, dict_conn, client):
    wb, _ = export_excel.build_workbook(dict_conn)
    facts = wb["Appointments"]
    api = client.get("/stats/sms-effect").json()

    assert sum(column(facts, "is_finished")) == api["with_sms"]["total"] + api["without_sms"]["total"]
    assert sum(column(facts, "is_no_show")) == api["with_sms"]["no_shows"] + api["without_sms"]["no_shows"]
    assert set(column(facts, "age_group")) <= {"0-12", "13-17", "18-34", "35-49", "50-64", "65+"}
    assert set(column(facts, "weekday_name")) <= {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday"}


def test_dates_are_real_dates_not_text(loaded_data, dict_conn):
    from datetime import datetime
    wb, _ = export_excel.build_workbook(dict_conn)
    assert all(isinstance(v, datetime) for v in column(wb["Appointments"], "scheduled_at")[:20])


def test_export_refuses_an_empty_database(dict_conn):
    with pytest.raises(export_excel.ExportError):
        export_excel.build_workbook(dict_conn)


def test_main_writes_the_file(loaded_data, tmp_path):
    out = tmp_path / "out" / "data.xlsx"
    assert export_excel.main(["--out", str(out)]) == 0
    assert load_workbook(out).sheetnames == SHEETS


def test_main_returns_1_and_writes_nothing_when_empty(tmp_path, capsys):
    out = tmp_path / "data.xlsx"
    assert export_excel.main(["--out", str(out)]) == 1
    assert not out.exists()
    assert "load_data.py" in capsys.readouterr().err
