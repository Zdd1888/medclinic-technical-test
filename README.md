# MedClinic Appointments Backend

![CI](https://github.com/Zdd1888/medclinic-technical-test/actions/workflows/ci.yml/badge.svg)

Technical test for a junior software engineer position.
Candidate: **SADUN ALRASHDI** (the test document spells the name "Sadoun Alhomidi").

Stack: Python 3.10+, FastAPI, PostgreSQL 16, psycopg 3 (plain SQL), Docker Compose, nginx,
scikit-learn, openpyxl, Streamlit and Plotly (dashboard), pytest, ruff, GitHub Actions.

Documentation: [docs/architecture.md](docs/architecture.md) (containers, networks, ports),
[docs/NETWORK.md](docs/NETWORK.md) (networking questions) and [docs/DASHBOARD.md](docs/DASHBOARD.md)
(optional guide to build the same report in Power BI).

## Status

| PR | Scope | State |
|----|-------|-------|
| 1 | Repo skeleton, `sql/schema.sql`, `scripts/generate_data.py` | done |
| 2 | `scripts/load_data.py`, REST API, pytest tests | done |
| 3 | SQL analytics (`/stats/*`, `sql/analytics.sql`) | done |
| 4 | Docker, compose, nginx, CI, `docs/NETWORK.md`, `docs/architecture.md` | done |
| Bonus | scikit-learn no-show model with `POST /predict/no-show`, Excel export, Streamlit dashboard | done |

## How to run everything with Docker

You need Docker with the Compose plugin. Three containers start: `nginx`, `api` and `db`
(see [docs/architecture.md](docs/architecture.md)).

```bash
# 1. Create your .env (it is git-ignored) and set POSTGRES_PASSWORD to your own value
cp .env.example .env

# 2. Build and start everything. It waits for the health checks (db first, then api, then nginx).
docker compose up --build

# 3. In another terminal: generate the CSV files and load them (one command)
docker compose exec api sh -c "python scripts/generate_data.py --today 2026-12-21 && python scripts/load_data.py --reset"

# 4. Use it. Only nginx is published, on port 8080
curl http://localhost:8080/api/health          # {"status":"ok","db":"ok"}
curl "http://localhost:8080/api/stats/sms-effect"
# Swagger UI: http://localhost:8080/api/docs
```

- `--today 2026-12-21` gives the same data as the numbers and screenshots in this README. Without it
  the generator uses today's date and the numbers change a little.
- If a variable is missing from `.env`, compose stops with a message that names it.
- The data stays in the named volume `pgdata`, so it survives `docker compose down` and restarts.
  `docker compose down --volumes` deletes it.
- The API (8000) and the database (5432) are not reachable from the host, only through nginx.
- In the examples below, replace `http://127.0.0.1:8000` by `http://localhost:8080/api` when you use Docker.

## Local setup (without Docker)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

cp .env.example .env          # then edit .env: set a password, and POSTGRES_HOST=localhost
set -a; source .env; set +a   # export the variables to the current shell

# A throw-away PostgreSQL 16 (values come from your shell, nothing is typed here):
docker run -d --name medclinic-pg -e POSTGRES_USER -e POSTGRES_PASSWORD -e POSTGRES_DB \
  -p 5432:5432 postgres:16

uvicorn app.main:app --reload   # API on http://127.0.0.1:8000, Swagger on /docs
```

## How to generate and load the data

```bash
python scripts/generate_data.py          # writes data/clinics.csv, patients.csv, appointments.csv
python scripts/load_data.py              # creates the tables if needed, cleans and loads the CSVs
python scripts/load_data.py --reset      # empty the tables first and load again
```

`generate_data.py` uses only the standard library. The same `--seed` gives the same files
(`--seed 7` gives a different dataset). The default output is 6 clinics, 330 patient rows
and 3,100 appointment rows, with about 3% dirty rows on purpose:

| File | Dirty rows |
|------|------------|
| `patients.csv` | missing or badly formatted phone (5), duplicate patients: same phone, slightly different name (5) |
| `appointments.csv` | `booked_at` after `scheduled_at` (47), `patient_id` that does not exist (46) |

`load_data.py` prints a summary. This is the real output for `--today 2026-12-21`:

```
patients: read 330 | loaded 322 | fixed 2 | rejected 8
    fixed       2  phone reformatted
    rejected    1  missing phone  (ids: 138)
    rejected    2  invalid phone format  (ids: 204, 233)
    rejected    5  duplicate patient (same phone as an earlier row)  (ids: 326, 327, 328, 329, 330)

appointments: read 3100 | loaded 3007 | fixed 0 | rejected 93
    rejected   46  patient does not exist (or was rejected)  (ids: 87, 186, 363, 454, 469 ...)
    rejected   47  booked_at is after scheduled_at  (ids: 327, 395, 405, 685, 710 ...)
```

"Fixed" rows are included in "loaded". The loader works in one transaction (all or nothing),
refuses to load into tables that already contain data unless you pass `--reset`, and moves the
id sequences after the biggest loaded id.
Against the containers, use the one command from the Docker section (the CSV files are
created inside the `api` container).

## Cleaning rules

| # | Rule | Result |
|---|------|--------|
| P1 | Text fields are trimmed and repeated spaces removed | fixed |
| P2 | Phone is reformatted to `05XXXXXXXX` when possible: `+966…`, `00966…`, `966…`, `5XXXXXXXX`, spaces, dashes, brackets | fixed |
| P3 | Phone is missing | rejected |
| P4 | Phone is still not `05` + 8 digits (too short, wrong prefix, letters) | rejected |
| P5 | Phone already used by an earlier patient (duplicate). The first row is kept. | rejected |
| P6 | Name or city missing, gender not M/F, birth date invalid or in the future, bad `created_at` | rejected |
| A1 | Patient does not exist or was rejected | rejected |
| A1b | Patient is a duplicate: the appointment is moved to the first patient | fixed |
| A2 | Clinic does not exist | rejected |
| A3 | `booked_at` is after `scheduled_at` (the two times are not swapped, because we cannot know which one is wrong) | rejected |
| A4 | Clinic already has a non-cancelled appointment at the same time | rejected |
| A5 | Bad id, status, date or boolean, or duplicate appointment id | rejected |
| A6 | Status is trimmed and lower-cased | fixed |

## How to run the tests

```bash
# environment from "Local setup" (PostgreSQL running, variables exported)
pytest
```

The tests create their own database (`POSTGRES_TEST_DB`, default `medclinic_test`), apply
`sql/schema.sql` to it and drop it at the end. `POSTGRES_DB` is replaced by the test database
name during the run, so the main database is never used. The database user needs the
`CREATEDB` right (the user created by the `postgres` Docker image has it).

104 tests cover the API (success, 404, 409, 422, invalid status change 400, invalid phone),
the cleaning rules, a full generate and load run, the stats (exact numbers on small datasets), the model (training, class
weight, 503 and 422 cases), the Excel export (checked against `/stats`), and the Docker and nginx
files (networks, published ports, health checks, no credentials in the compose file).

Lint: `ruff check .` (rules are in `ruff.toml`). GitHub Actions runs both on every push and pull
request (`.github/workflows/ci.yml`), on Python 3.10 and 3.12, and also builds the compose project
and checks it through nginx.

## Example requests

```bash
curl http://127.0.0.1:8000/health
# {"status":"ok","db":"ok"}

curl "http://127.0.0.1:8000/patients?city=Jeddah&page=1&size=2"
curl http://127.0.0.1:8000/patients/99999
# 404 {"detail":"Patient not found"}

curl -X POST http://127.0.0.1:8000/patients -H 'Content-Type: application/json' \
  -d '{"full_name":"Sara Alharbi","gender":"F","birth_date":"1995-03-10","phone":"0559998888","city":"Jeddah"}'
# 201 {...}      the same phone again -> 409 {"detail":"Phone number is already used"}

curl -X POST http://127.0.0.1:8000/appointments -H 'Content-Type: application/json' \
  -d '{"patient_id":1,"clinic_id":1,"scheduled_at":"2030-01-15T10:00:00","sms_reminder":true}'
# 201 {...}      same clinic and time again -> 409, a time in the past -> 422

curl -X PATCH http://127.0.0.1:8000/appointments/1/status -H 'Content-Type: application/json' \
  -d '{"status":"completed"}'
# 200 {...}      changing it again -> 400

curl "http://127.0.0.1:8000/appointments?clinic_id=1&status=no_show&from=2026-06-01&to=2026-06-30"

curl "http://127.0.0.1:8000/stats/no-show-rate?group_by=clinic"     # or weekday, month
curl "http://127.0.0.1:8000/stats/top-no-show-patients?limit=5"
curl http://127.0.0.1:8000/stats/lead-time
curl http://127.0.0.1:8000/stats/sms-effect
# {"with_sms":{"total":1378,"no_shows":207,"no_show_rate_pct":15.02},
#  "without_sms":{"total":978,"no_shows":360,"no_show_rate_pct":36.81},"reduction_pct_points":21.79}
```

| Endpoint | Success | Errors |
|----------|---------|--------|
| `GET /health` | 200 | |
| `GET /patients` | 200 | 422 bad `page` or `size` (max 100) |
| `GET /patients/{id}` | 200 | 404 |
| `POST /patients` | 201 | 422 bad phone, gender or birth date; 409 phone already used |
| `GET /appointments` | 200 | 422 bad status or dates, or `from` after `to` |
| `POST /appointments` | 201 | 422 time in the past; 404 unknown patient or clinic; 409 clinic already booked |
| `PATCH /appointments/{id}/status` | 200 | 404; 400 wrong new status or appointment is not `scheduled` |
| `GET /stats/no-show-rate?group_by=clinic\|weekday\|month` | 200 | 422 unknown `group_by` |
| `GET /stats/top-no-show-patients?limit=5` | 200 | 422 `limit` outside 1..100 |
| `GET /stats/lead-time` | 200 | |
| `GET /stats/sms-effect` | 200 | |
| `POST /predict/no-show` | 200 | 422 invalid features; 503 model not trained yet |

If the database is down, `/health` still answers 200 with `"db": "down"` and the other
endpoints answer 503.

## SQL analytics

All numbers are computed in PostgreSQL (`GROUP BY`, `JOIN`, `FILTER`, `RANK() OVER`), never by
loading rows into Python. The raw queries are in `sql/analytics.sql`. The API reads that same file
(`app/queries.py` finds each query by its `-- name:` line), so the file and the API cannot differ.

| Endpoint | What it returns |
|----------|-----------------|
| `/stats/no-show-rate` | `no_show / (completed + no_show) * 100` per clinic, weekday (Sunday first) or month (`YYYY-MM`), with total, no-shows and a `rank` (1 = highest rate) |
| `/stats/top-no-show-patients` | patients with the most no-shows (`RANK()` handles ties) |
| `/stats/lead-time` | average days between `booked_at` and `scheduled_at` per status |
| `/stats/sms-effect` | no-show rate with and without SMS reminder, and `reduction_pct_points` (without minus with) |

## Bonus: no-show prediction model (scikit-learn)

```bash
python scripts/train_model.py          # reads the database, saves models/no_show_model.joblib
# with Docker: docker compose exec api python scripts/train_model.py
```

```bash
curl -X POST http://127.0.0.1:8000/predict/no-show -H 'Content-Type: application/json' \
  -d '{"lead_time_days": 25, "weekday": 0, "age": 22, "sms_reminder": false}'
# {"no_show_probability":0.7797,"prediction":"no_show","threshold":0.5}
```

`weekday` is 0 for Sunday to 6 for Saturday. If the model has not been trained yet the endpoint
answers 503 with the command to run.

**How it works** (code in `app/ml.py`):
- Data: the finished appointments (completed or no-show), read with the SQL query
  `no_show_training_data` in `sql/analytics.sql`.
- Features: lead time in days, weekday, age on the day of the visit, SMS reminder.
- Model: logistic regression (numbers scaled, weekday one-hot encoded), because it is simple and
  easy to explain. A probability of 0.5 or more is predicted as "no_show".
- 25% of the rows are kept for testing (`random_state=42`).

**Results** on the test part, for the no-show class (example run: 2,356 finished appointments,
24.1% no-shows, 589 test rows; the data is generated, so your numbers can differ a little):

| Model | Accuracy | Precision | Recall | F1 | ROC-AUC |
|-------|---------:|----------:|-------:|---:|--------:|
| Always predict "attend" (baseline) | 0.759 | 0.000 | 0.000 | - | - |
| Logistic regression, no class weight | 0.764 | 0.588 | 0.070 | 0.126 | 0.672 |
| **Logistic regression, balanced (the saved model)** | 0.620 | 0.348 | 0.662 | 0.456 | 0.672 |

Confusion matrix of the saved model: 271 true negatives, 176 false positives, 48 false negatives,
94 true positives.

**How I handled the class imbalance.** Only about 1 appointment in 4 is a no-show, so accuracy is
misleading: a model that says "everybody attends" is right 76% of the time and finds no no-show.
I did three things:
1. The train/test split is *stratified*, so both parts keep the same share of no-shows.
2. The model is trained with `class_weight="balanced"`: a mistake on a no-show costs about 3 times
   more than a mistake on an attended appointment. Without it the model almost never predicts a
   no-show (recall 0.07).
3. I judge the model with precision, recall, F1 and ROC-AUC for the no-show class, not accuracy.
   The balanced model has a lower accuracy, but it finds 66% of the real no-shows.

**How to read it.** Of the patients flagged as likely no-shows, about 35% really miss the
appointment (precision), and the model finds about two thirds of all the no-shows (recall). That
is acceptable if the action is cheap, such as sending an extra reminder. The scores are modest on
purpose: in the generated data only the SMS reminder and a long lead time change the no-show
probability, while age and weekday carry no signal. I did not tune the model to look better.
With more time I would choose the threshold from the cost of a missed appointment, add more
features (clinic, patient history) and use cross-validation.

## Bonus: dashboard (Streamlit)

`dashboard/app.py` shows the no-show numbers by clinic, weekday, month and SMS reminder, and the
patients with the most no-shows. It reads the Excel export by default, with filters for clinic,
city, SMS reminder and month. The "Live API" switch reads the `/stats` endpoints instead.

```bash
docker compose exec api python scripts/export_excel.py
docker compose cp api:/app/exports/medclinic_dashboard_data.xlsx .
pip install -U streamlit plotly pandas openpyxl
streamlit run dashboard/app.py
```

![Dashboard](docs/dashboard.png)

## Assumptions
- Stats leave out `scheduled` (not happened yet) and `cancelled` appointments when computing the
  no-show rate, because neither can be a no-show yet. Weekday and month use `scheduled_at`
  (the day of the visit), not the booking day.
- All timestamps are `TIMESTAMP` without time zone and mean Asia/Riyadh local time. A time sent
  with a time zone is converted to Riyadh time first.
- `phone` is required, unique and must match Saudi mobile format `05XXXXXXXX`. The API accepts
  only this format; the loader also accepts the formats listed in the cleaning rules.
- A clinic cannot have two non-cancelled appointments at the same `scheduled_at` (partial unique
  index). A cancelled appointment frees the slot. The index also protects against two requests
  arriving at the same time.
- `booked_at` must not be after `scheduled_at` (CHECK constraint). The API sets `booked_at` to the
  current time.
- The phone number identifies a person: the loader treats a second row with the same phone as a
  duplicate, even if the name is a little different.
- `GET /appointments` is also paginated (`page`, `size`, same rules as patients), because the
  table has thousands of rows. Both `from` and `to` dates are inclusive.
- Any appointment that is `scheduled` can be marked `completed`, `cancelled` or `no_show`,
  including one in the future.
- Generated appointments only reference valid, non-duplicate patients (apart from the
  intentionally orphaned ones), so a rejected patient does not make the number of rejected
  appointments grow.
- The model is trained only on finished appointments (completed or no-show), the same rows as the
  no-show rate. `POST /predict/no-show` takes the four features directly and does not look at the
  database. The model file is created by `scripts/train_model.py` and is not committed.
- Working days in the generated data are Sunday to Thursday, 08:00 to 15:30, every 30 minutes.
- No-show probability in the generated data is higher without an SMS reminder and for long lead
  times, so `/stats/sms-effect` will show a visible difference. This is synthetic data.

## Finished / not finished / improvements

**Finished**
- Part 1: schema with constraints, data generator with about 3% dirty rows, loader with cleaning
  rules and a summary, the REST API, SQL analytics, and the pytest suite on its own database.
- Part 2: Dockerfile (slim, cached dependencies, non-root), compose with `api`, `db` and `nginx`,
  two networks, one published port, health checks, named volume, nginx config with the three
  forwarded headers, GitHub Actions, `docs/architecture.md` and `docs/NETWORK.md`.

**Bonus**
- Done: the scikit-learn model with `POST /predict/no-show`, with its metrics above.
- Done: the Streamlit dashboard, with a screenshot in `docs/`.

**Not done**
- HTTPS. nginx listens on port 80 only. The theory is explained in `docs/NETWORK.md`.

**What I would improve with more time**
- TLS in nginx (a certificate from Let's Encrypt, or a load balancer in front).
- Database migrations with Alembic instead of one `schema.sql`, and a connection pool instead of
  one connection per request.
- Authentication for the API, and rate limiting in nginx.
- nginx resolves `api` when it starts. If only the `api` container is recreated, nginx must be
  restarted (`docker compose restart nginx`); a resolver with a short TTL would remove this.
- More filters and a `GET /clinics` endpoint so clients can find clinic ids.

## Approximate hours spent
About 10 hours.
