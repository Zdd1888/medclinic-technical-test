-- MedClinic analytics queries (PostgreSQL 16).
-- The API reads this file: each query starts with a "-- name: <query_name>" line.
-- You can also paste any query into psql.
--
-- Definition used everywhere:
--   no-show rate (%) = no_show / (completed + no_show) * 100
-- "scheduled" (has not happened yet) and "cancelled" are left out of the rate.

-- name: no_show_rate_by_clinic
WITH grouped AS (
    SELECT c.id::text AS key,
           c.name     AS label,
           c.id       AS sort_order,
           count(*)   AS total,
           count(*) FILTER (WHERE a.status = 'no_show') AS no_shows
    FROM appointments a
    JOIN clinics c ON c.id = a.clinic_id
    WHERE a.status IN ('completed', 'no_show')
    GROUP BY c.id, c.name
)
SELECT key, label, total, no_shows,
       round(100.0 * no_shows / total, 2)                AS no_show_rate_pct,
       RANK() OVER (ORDER BY no_shows::numeric / total DESC) AS rank
FROM grouped
ORDER BY sort_order;

-- name: no_show_rate_by_weekday
-- Weekday of the visit (scheduled_at). dow: 0 = Sunday ... 6 = Saturday.
WITH grouped AS (
    SELECT extract(dow FROM a.scheduled_at)::int AS sort_order,
           count(*) AS total,
           count(*) FILTER (WHERE a.status = 'no_show') AS no_shows
    FROM appointments a
    WHERE a.status IN ('completed', 'no_show')
    GROUP BY 1
)
SELECT sort_order::text AS key,
       (ARRAY['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'])[sort_order + 1] AS label,
       total, no_shows,
       round(100.0 * no_shows / total, 2)                AS no_show_rate_pct,
       RANK() OVER (ORDER BY no_shows::numeric / total DESC) AS rank
FROM grouped
ORDER BY sort_order;

-- name: no_show_rate_by_month
-- Month of the visit (scheduled_at), as YYYY-MM.
WITH grouped AS (
    SELECT to_char(a.scheduled_at, 'YYYY-MM') AS label,
           count(*) AS total,
           count(*) FILTER (WHERE a.status = 'no_show') AS no_shows
    FROM appointments a
    WHERE a.status IN ('completed', 'no_show')
    GROUP BY 1
)
SELECT label AS key, label, total, no_shows,
       round(100.0 * no_shows / total, 2)                AS no_show_rate_pct,
       RANK() OVER (ORDER BY no_shows::numeric / total DESC) AS rank
FROM grouped
ORDER BY label;

-- name: top_no_show_patients
-- Patients with the most no-shows. RANK() gives the same rank to patients with the same count;
-- ties are listed by the smaller patient id first.
SELECT p.id AS patient_id,
       p.full_name,
       p.city,
       count(*) AS no_shows,
       RANK() OVER (ORDER BY count(*) DESC) AS rank
FROM appointments a
JOIN patients p ON p.id = a.patient_id
WHERE a.status = 'no_show'
GROUP BY p.id, p.full_name, p.city
ORDER BY no_shows DESC, p.id
LIMIT %(limit)s;

-- name: lead_time_by_status
-- Average days between booking and the visit, per status.
SELECT status,
       count(*) AS appointments,
       round((avg(extract(epoch FROM (scheduled_at - booked_at)) / 86400.0))::numeric, 2) AS avg_lead_days
FROM appointments
GROUP BY status
ORDER BY status;

-- name: sms_effect
-- No-show rate with (true) and without (false) an SMS reminder.
SELECT sms_reminder,
       count(*) AS total,
       count(*) FILTER (WHERE status = 'no_show') AS no_shows,
       round(100.0 * count(*) FILTER (WHERE status = 'no_show') / count(*), 2) AS no_show_rate_pct
FROM appointments
WHERE status IN ('completed', 'no_show')
GROUP BY sms_reminder
ORDER BY sms_reminder DESC;

-- name: no_show_training_data
-- One row per finished appointment. These are the features and the target of the no-show
-- model (see app/ml.py). weekday: 0 = Sunday. age: in years, on the day of the visit.
SELECT (extract(epoch FROM (a.scheduled_at - a.booked_at)) / 86400.0)::float AS lead_time_days,
       extract(dow FROM a.scheduled_at)::int                                  AS weekday,
       extract(year FROM age(a.scheduled_at::date, p.birth_date))::int        AS age,
       a.sms_reminder::int                                                    AS sms_reminder,
       (a.status = 'no_show')::int                                            AS no_show
FROM appointments a
JOIN patients p ON p.id = a.patient_id
WHERE a.status IN ('completed', 'no_show')
ORDER BY a.id;

-- ---------------------------------------------------------------------------
-- Tables for the Excel file used by Power BI (scripts/export_excel.py)
-- ---------------------------------------------------------------------------

-- name: export_appointments
-- Fact table: one row per appointment, with ready-made columns for charts.
WITH base AS (
    SELECT a.id, a.patient_id, a.clinic_id, a.scheduled_at, a.booked_at, a.status, a.sms_reminder,
           extract(year FROM age(a.scheduled_at::date, p.birth_date))::int AS age
    FROM appointments a
    JOIN patients p ON p.id = a.patient_id
)
SELECT id                                         AS appointment_id,
       patient_id,
       clinic_id,
       scheduled_at,
       booked_at,
       status,
       CASE WHEN sms_reminder THEN 'Yes' ELSE 'No' END AS sms_reminder,
       round((extract(epoch FROM (scheduled_at - booked_at)) / 86400.0)::numeric, 2)::float AS lead_days,
       CASE WHEN status IN ('completed', 'no_show') THEN 1 ELSE 0 END AS is_finished,
       CASE WHEN status = 'no_show' THEN 1 ELSE 0 END                 AS is_no_show,
       extract(dow FROM scheduled_at)::int                            AS weekday_number,
       (ARRAY['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'])
           [extract(dow FROM scheduled_at)::int + 1]                  AS weekday_name,
       to_char(scheduled_at, 'YYYY-MM')                               AS month,
       age                                                            AS age_at_visit,
       CASE WHEN age < 13 THEN '0-12'
            WHEN age < 18 THEN '13-17'
            WHEN age < 35 THEN '18-34'
            WHEN age < 50 THEN '35-49'
            WHEN age < 65 THEN '50-64'
            ELSE '65+' END                                            AS age_group
FROM base
ORDER BY id;

-- name: export_clinics
SELECT id AS clinic_id, name AS clinic_name, specialty, city
FROM clinics
ORDER BY id;

-- name: export_patients
-- No names and no phone numbers: they are not needed for charts.
SELECT id AS patient_id, gender, birth_date, city
FROM patients
ORDER BY id;
