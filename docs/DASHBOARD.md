# Power BI dashboard guide

Goal: a one-page dashboard about **no-shows** (patients who miss their appointment), built from
the data of this project. Time needed: about 1 to 2 hours.

You get the data in an Excel file made by `scripts/export_excel.py`. This guide tells you what to
click and which fields to use. The look (colors, layout, titles) is your design.

> Screenshots of the finished dashboard go in this folder (`docs/`). See step 9.

## 1. What you need

- **Power BI Desktop** (free, Windows only, from the Microsoft Store or microsoft.com).
- **On Mac or Linux:** upload the Excel file to Power BI in the browser (app.powerbi.com) and
  build the same visuals there. The steps are similar but the Model view is limited. Another
  option is Excel PivotCharts on the same file.

## 2. Get the Excel file

The data must be loaded first (see the README).

```bash
# With Docker (the database is not published to the host, so export inside the container):
docker compose exec api python scripts/export_excel.py
docker compose cp api:/app/exports/medclinic_dashboard_data.xlsx .

# Without Docker:
python scripts/export_excel.py          # writes exports/medclinic_dashboard_data.xlsx
```

The workbook has one **About** sheet and nine sheets that are Excel Tables:

| Table | Rows | What it is |
|-------|------|------------|
| `tblAppointments` | one per appointment | Fact table with ready-made columns: `is_finished`, `is_no_show`, `lead_days`, `weekday_name`, `weekday_number`, `month`, `age_at_visit`, `age_group`, `sms_reminder` (Yes/No) |
| `tblClinics` | one per clinic | `clinic_id`, `clinic_name`, `specialty`, `city` |
| `tblPatients` | one per patient | `patient_id`, `gender`, `birth_date`, `city` (no names or phones) |
| `tblNoShowByClinic`, `tblNoShowByWeekday`, `tblNoShowByMonth`, `tblTopNoShowPatients`, `tblLeadTime`, `tblSmsEffect` | a few rows each | The same numbers as the `/stats` endpoints. Use them to check your own numbers. |

**No-show rate** = no-shows / (completed + no-shows). Appointments that are still `scheduled` or
were `cancelled` are not counted.

## 3. Import the data

1. Open Power BI Desktop, then **Home > Get data > Excel workbook** and choose the file.
2. In the Navigator, tick **tblAppointments, tblClinics, tblPatients** and the summary tables
   (`tbl...`). Do not tick the *About* sheet.
3. Click **Transform data** and check the column types (the type icon in each header):
   - `scheduled_at`, `booked_at`: *Date/Time*
   - `birth_date`: *Date*
   - `lead_days`, `avg_lead_days`, `no_show_rate_pct`: *Decimal number*
   - ids, counts, `weekday_number`, `age_at_visit`, `is_finished`, `is_no_show`: *Whole number*
4. **Close & Apply**.

## 4. Build the model (Model view, the third icon on the left)

1. Drag `tblAppointments[clinic_id]` onto `tblClinics[clinic_id]`.
   Cardinality must be **Many to one**, filter direction **Single**.
2. Drag `tblAppointments[patient_id]` onto `tblPatients[patient_id]` (same settings).
3. Leave the summary tables (`tblNoShowBy...`, `tblLeadTime`, ...) without relationships.
4. **Sort the weekday names.** Select the column `weekday_name` in `tblAppointments`, then
   *Column tools > Sort by column > weekday_number*. Do the same for `tblNoShowByWeekday`.
   Without this, Friday comes before Monday (alphabetical order).

## 5. Create the measures

Select `tblAppointments`, then **Table tools > New measure**, and paste each line one by one:

```DAX
Total Appointments = COUNTROWS ( tblAppointments )

Finished Appointments = SUM ( tblAppointments[is_finished] )

No-Shows = SUM ( tblAppointments[is_no_show] )

No-Show Rate = DIVIDE ( [No-Shows], [Finished Appointments] )

Avg Lead Days = AVERAGE ( tblAppointments[lead_days] )

No-Show Rate With SMS =
    CALCULATE ( [No-Show Rate], tblAppointments[sms_reminder] = "Yes" )

No-Show Rate Without SMS =
    CALCULATE ( [No-Show Rate], tblAppointments[sms_reminder] = "No" )

SMS Reduction (points) =
    ( [No-Show Rate Without SMS] - [No-Show Rate With SMS] ) * 100
```

Set the format of every rate measure: *Measure tools > Format > Percentage, 1 decimal*.
`No-Show Rate` is a fraction (0.24 shows as 24.0%), while the column `no_show_rate_pct` in the
summary tables is already a percentage number (24.07).

`DIVIDE` returns blank instead of an error when a filter leaves no finished appointments.

## 6. Pages and visuals

One page, 16:9. Suggested grid (you decide the final look):

```
+--------------------------------------------------------------------------+
| Title and subtitle                      slicers: clinic | city | SMS | month |
+----------------+----------------+----------------+-----------------------+
| Total          | Finished       | No-show rate   | Avg lead days         |
| appointments   | appointments   | (big card)     | (card)                |
+----------------+----------------+----------------+-----------------------+
| No-show rate by clinic (bar)    | No-show rate by month (line)           |
+---------------------------------+----------------------------------------+
| By weekday (column) | SMS effect (column) | By age group (column)          |
+---------------------+---------------------+--------------------------------+
| Top 10 no-show patients (table)  | Lead time by status (bar)               |
+----------------------------------+-----------------------------------------+
```

| Visual | Fields | Notes |
|--------|--------|-------|
| 4 **Cards** | `[Total Appointments]`, `[Finished Appointments]`, `[No-Show Rate]`, `[Avg Lead Days]` | The no-show rate is the main number: make it the biggest. |
| **Bar chart** (clinics) | Y axis `tblClinics[clinic_name]`, X axis `[No-Show Rate]` | Sort descending (`...` menu > Sort axis). Add data labels. |
| **Line chart** (months) | X axis `tblAppointments[month]`, Y axis `[No-Show Rate]` | Month is text like `2026-06`, which sorts correctly. The last month may be partial. |
| **Column chart** (weekday) | X axis `tblAppointments[weekday_name]`, Y axis `[No-Show Rate]` | Needs the *Sort by column* from step 4. |
| **Column chart** (SMS) | X axis `tblAppointments[sms_reminder]`, Y axis `[No-Show Rate]` | Two bars: Yes and No. This is the most important message of the dashboard. |
| **Column chart** (age) | X axis `tblAppointments[age_group]`, Y axis `[No-Show Rate]` | The age groups sort correctly as text. |
| **Table** (top patients) | `tblTopNoShowPatients`: `rank`, `full_name`, `city`, `no_shows` | Fixed to the top 10; it does not react to slicers (see below). |
| **Bar chart** (lead time) | Y axis `tblAppointments[status]`, X axis `[Avg Lead Days]` | Built from the fact table, so it reacts to slicers. |
| 4 **Slicers** | `tblClinics[clinic_name]`, `tblPatients[city]`, `tblAppointments[sms_reminder]`, `tblAppointments[month]` | Use *Dropdown* style for clinic and city to save space. |

**Why the top-patients table does not react to slicers:** it comes from a summary table that has
no relationship with the other tables. If you want it to react, build it from the fact table
instead (this needs the patient names, which this export leaves out on purpose).

## 7. Design tips

- **Title says the message.** For example: "Patients without an SMS reminder miss their
  appointment more than twice as often". Use the numbers of your own data.
- Use 2 or 3 colors only: one main color, one highlight color for "bad" values.
  *View > Themes* changes all visuals at once.
- Show **data labels** and remove what you do not need (gridlines, axis titles that repeat the
  visual title).
- Keep the same number of decimals everywhere (1 decimal for percentages).
- *Format > Align* and *Distribute* keep the visuals tidy. Leave empty space between them.
- Add an average line to the bar charts: *Analytics pane > Average line*.
- Highlight clinics above average: *Format > Visual > Bars > Colors > fx* (conditional colors).
- Add a **tooltip** with the number of finished appointments, so small groups are not misread.
- Hover over each visual and check that it reacts when you click a slicer.

## 8. Check your numbers

Your dashboard with no slicer selected must match the API:

```bash
curl http://localhost:8080/api/stats/sms-effect
curl "http://localhost:8080/api/stats/no-show-rate?group_by=clinic"
```

| Dashboard | Must equal |
|-----------|------------|
| `[No-Show Rate With SMS]` and `[No-Show Rate Without SMS]` | `with_sms` and `without_sms` `no_show_rate_pct` of `/stats/sms-effect` |
| `[SMS Reduction (points)]` | `reduction_pct_points` |
| Bar chart by clinic | `/stats/no-show-rate?group_by=clinic` (also the table `tblNoShowByClinic`) |
| `[Finished Appointments]` | the two `total` values of `/stats/sms-effect` added together |

Example, with the data generated on 2026-12-21 (seed 42; your numbers can differ a little because the
generator uses today's date): `[Finished Appointments]` = 2,356, `[No-Show Rate]` = 24.1%,
without SMS 36.8%, with SMS 15.0%, reduction 21.8 points.

## 9. Screenshots and what to commit

1. Take a screenshot of the finished page (Windows: `Win + Shift + S`) and save it as
   `docs/dashboard-overview.png`. You can add more screenshots (model view, slicer selected).
2. Add it to the README, for example:
   `![Dashboard](docs/dashboard-overview.png)`
3. Optional: *File > Save as* `docs/powerbi/medclinic.pbix`, and *File > Export > PDF*.
   The `.pbix` contains the (synthetic) data.
4. Do **not** commit the Excel file or CSV files (they are generated and git-ignored).

## 10. When the data changes

Run the export again (step 2), replace the Excel file, and click **Home > Refresh** in Power BI.
If you move the file, use *Transform data > Data source settings > Change source*.

## 11. Common problems

| Problem | Fix |
|---------|-----|
| Weekdays in the wrong order | Step 4, *Sort by column*. |
| A date is shown as text | Transform data: change the type to *Date/Time*. |
| Numbers show many decimals | Select the column or measure > Format > Decimal places. |
| Slicer changes nothing in a chart | That chart uses a summary table without a relationship. Build it from `tblAppointments`. |
| "Can't create relationship" | Both columns must have the same type (whole number), and one side must have unique values. |
| Rate shows 2407% instead of 24.1% | The column `no_show_rate_pct` is already a percentage number (24.07). Format it as a plain number, or use the measure `[No-Show Rate]` (a fraction) with the *Percentage* format. |
