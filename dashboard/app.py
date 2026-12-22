"""MedClinic | Patient No-Show Analytics Dashboard (Streamlit + Plotly).

Install:  pip install -U streamlit plotly pandas openpyxl
Run:      streamlit run dashboard/app.py          (from the project root)

Data: medclinic_dashboard_data.xlsx in the project root, made by scripts/export_excel.py.
The "Live API" switch reads the /stats endpoints instead. If the API is off, Excel stays on screen.

No-show rate = no-shows / finished appointments, where finished = completed + no-show.
"""
from __future__ import annotations

import html
import json
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from streamlit import config
from streamlit.delta_generator import DeltaGenerator

# ---------- settings ----------
NAVY, CORAL, SLATE = "#0F4C81", "#D9534F", "#64748B"
PAGE, CARD, BORDER = "#F8FAFC", "#FFFFFF", "#E2E8F0"

EXCEL_FILE = Path(__file__).resolve().parents[1] / "medclinic_dashboard_data.xlsx"
# Tried in this order. The second address is the nginx of this project's docker-compose.yml.
API_URLS = ("http://localhost", "http://localhost:8080/api")

SMS_LABELS = {"Yes": "With SMS", "No": "Without SMS"}
# Name on the page: column. One more entry is one more filter, for example "Specialty": "specialty".
FILTERS = {"Clinic": "clinic_name", "City": "city", "SMS Reminder": "sms", "Month": "month"}
MARGIN = {"l": 0, "r": 0, "t": 10, "b": 0}  # around each chart, in pixels

STREAMLIT_OPTIONS = {
    "theme.base": "light", "theme.primaryColor": NAVY, "theme.textColor": NAVY,
    "theme.backgroundColor": PAGE, "theme.secondaryBackgroundColor": CARD,
    "theme.borderColor": BORDER, "theme.showWidgetBorder": True,
    "client.toolbarMode": "viewer",  # hides the Deploy button
}
CSS = f"""<style>
[data-testid="stMainBlockContainer"] {{ max-width: 1400px; padding-top: 3.75rem; padding-bottom: 2rem; }}
.title {{ font-size: 1.75rem; font-weight: 700; line-height: 1.3; }}
.note {{ color: {SLATE}; font-size: .875rem; }}
.kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 1rem; }}
@media (max-width: 900px) {{ .kpis {{ grid-template-columns: repeat(2, 1fr); }} }}
.kpi, [class*="st-key-card-"] {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px; }}
.kpi {{ padding: .9rem 1.2rem; }}
.kpi-label {{ color: {SLATE}; font-weight: 600; }}
.kpi-value {{ font-size: 2.1rem; font-weight: 700; line-height: 1.3; }}
.card-title {{ font-weight: 600; line-height: 1.35; }}
.patients {{ width: 100%; border-collapse: collapse; font-size: .875rem; }}
.patients th {{ color: {SLATE}; font-weight: 600; text-align: left; }}
.patients th, .patients td {{ padding: .22rem .3rem; border-bottom: 1px solid {BORDER}; }}
.patients th:last-child, .patients td:last-child {{ text-align: right; }}
</style>"""


# ---------- data ----------
@dataclass(frozen=True)
class Stats:
    """Everything on the page. The Excel file and the live API both end up in this shape."""

    finished: int
    no_shows: int
    by_sms: pd.DataFrame  # the by_* tables have the columns: label, finished, no_shows, rate
    by_weekday: pd.DataFrame
    by_clinic: pd.DataFrame
    by_month: pd.DataFrame
    top_patients: pd.DataFrame  # rank, full_name, city, no_shows

    @property
    def rate(self) -> float | None:
        """No-show rate in %. None when nothing is finished, so an empty filter never divides by zero."""
        return 100 * self.no_shows / self.finished if self.finished else None

    @property
    def sms_rates(self) -> tuple[float, float] | None:
        """(rate without SMS, rate with SMS), or None when one of the two groups is empty."""
        rates = dict(zip(self.by_sms["label"], self.by_sms["rate"], strict=True))
        return (rates["Without SMS"], rates["With SMS"]) if len(rates) == 2 else None


def add_rate(groups: pd.DataFrame) -> pd.DataFrame:
    """Add the no-show rate in %. Groups without finished appointments are dropped first (no x / 0)."""
    groups = groups[groups["finished"] > 0]
    return groups.assign(rate=100 * groups["no_shows"] / groups["finished"])


@st.cache_data(show_spinner="Reading the Excel file...")
def load_excel(path: str, modified: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (finished appointments with their clinic, top no-show patients).

    `modified` is not used here: it is part of the cache key, so a new export is read again.
    """
    sheets = pd.read_excel(path, sheet_name=["Appointments", "Clinics", "TopNoShowPatients"])
    appointments = sheets["Appointments"][
        ["clinic_id", "is_finished", "is_no_show", "sms_reminder", "weekday_number", "weekday_name", "month"]
    ]
    clinics = sheets["Clinics"][["clinic_id", "clinic_name", "specialty", "city"]]
    data = appointments.merge(clinics, on="clinic_id", how="left", validate="many_to_one")
    data = data.assign(
        clinic_name=data["clinic_name"].str.removesuffix(" Clinic"),
        sms=data["sms_reminder"].map(SMS_LABELS),
    )
    if data.isna().any(axis=None):
        raise ValueError("The sheet Appointments or Clinics has an empty or unknown value.")
    data = data[data["is_finished"] == 1]  # scheduled and cancelled never count in a no-show rate
    return data, sheets["TopNoShowPatients"][["rank", "full_name", "city", "no_shows"]]


def excel_stats(appointments: pd.DataFrame, top_patients: pd.DataFrame) -> Stats:
    def group(*keys: str) -> pd.DataFrame:
        """One row per group, sorted by the keys. The last key is the label on the chart."""
        sums = appointments.groupby(list(keys), as_index=False)[["is_finished", "is_no_show"]].sum()
        names = {keys[-1]: "label", "is_finished": "finished", "is_no_show": "no_shows"}
        return add_rate(sums.rename(columns=names))

    return Stats(
        finished=int(appointments["is_finished"].sum()),
        no_shows=int(appointments["is_no_show"].sum()),
        by_sms=group("sms"),
        by_weekday=group("weekday_number", "weekday_name"),
        by_clinic=group("clinic_name"),
        by_month=group("month"),
        top_patients=top_patients,
    )


@st.cache_data(ttl=30, show_spinner="Reading the live API...")
def fetch_stats(base_url: str) -> dict[str, Any]:
    """The JSON of the /stats endpoints. Errors are raised, so they are never cached."""
    endpoints = {
        "sms": "sms-effect",
        "weekday": "no-show-rate?group_by=weekday",
        "clinic": "no-show-rate?group_by=clinic",
        "month": "no-show-rate?group_by=month",
        "top": "top-no-show-patients?limit=10",
    }
    # Localhost must not go through a proxy or VPN from the Mac's network settings.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    answers = {}
    for name, endpoint in endpoints.items():
        with opener.open(f"{base_url}/stats/{endpoint}", timeout=3) as response:
            answers[name] = json.load(response)
    return answers


def api_stats(raw: dict[str, Any]) -> Stats:
    def table(rows: list[dict[str, Any]]) -> pd.DataFrame:
        groups = pd.DataFrame(rows, columns=["label", "total", "no_shows"])
        groups["label"] = groups["label"].str.removesuffix(" Clinic")
        return add_rate(groups.rename(columns={"total": "finished"}))

    sms = {"With SMS": raw["sms"]["with_sms"], "Without SMS": raw["sms"]["without_sms"]}
    by_sms = table([{"label": label, **group} for label, group in sms.items() if group])
    return Stats(
        finished=int(by_sms["finished"].sum()),
        no_shows=int(by_sms["no_shows"].sum()),
        by_sms=by_sms,
        by_weekday=table(raw["weekday"]["items"]),
        by_clinic=table(raw["clinic"]["items"]),
        by_month=table(raw["month"]["items"]),
        top_patients=pd.DataFrame(raw["top"]["items"], columns=["rank", "full_name", "city", "no_shows"]),
    )


# ---------- titles ----------
def peak(groups: pd.DataFrame) -> str | None:
    """The label with the highest rate, or None when there is no single highest one."""
    highest = groups.loc[groups["rate"] == groups["rate"].max(), "label"]
    return str(highest.iloc[0]) if len(groups) > 1 and len(highest) == 1 else None


def sms_title(rates: tuple[float, float] | None) -> str:
    if rates and rates[0] > 0:
        without_sms, with_sms = rates
        cut = round(100 * (without_sms - with_sms) / without_sms)
        if cut > 50:
            return f"SMS Reminders Cut No-Show Rate by More Than Half (-{cut}% Reduction)"
        if cut > 0:
            return f"SMS Reminders Cut No-Show Rate (-{cut}% Reduction)"
    return "No-Show Rate by SMS Reminder"


def month_title(months: pd.Series) -> str:
    dates = pd.to_datetime(months, format="%Y-%m")
    first, last = dates.min(), dates.max()
    span = f"{last:%b %Y}"
    if first != last:
        span = f"{first:%b} - {span}" if first.year == last.year else f"{first:%b %Y} - {span}"
    return f"Monthly No-Show Rate Trend ({span})"


# ---------- charts ----------
def hover_text(groups: pd.DataFrame) -> list[str]:
    return [f"{g.label}: {g.rate:.2f}% ({g.no_shows:,} of {g.finished:,})" for g in groups.itertuples()]


def bar_chart(
    groups: pd.DataFrame, alert: str | None, horizontal: bool = False, counts: bool = False
) -> go.Figure:
    """Bars with the rate outside. The `alert` bar is coral, the others are navy."""
    names, rates = groups["label"], groups["rate"]
    text = [f"{rate:.2f}%" for rate in rates]
    if counts:
        text = [f"{g.rate:.2f}%  ({g.no_shows:,} / {g.finished:,})" for g in groups.itertuples()]
    figure = go.Figure(go.Bar(
        x=rates if horizontal else names,
        y=names if horizontal else rates,
        orientation="h" if horizontal else "v",
        width=min(0.5, 0.15 * len(groups)),  # one or two bars stay thin
        marker_color=[CORAL if name == alert else NAVY for name in names],
        text=text, textposition="outside", constraintext="none", cliponaxis=False,
        hovertext=hover_text(groups), hoverinfo="text",
    ))
    # The longest bar fills the plot and its text goes into the margin, so no text is cut off.
    values = {"visible": False, "range": [0, max(rates.max(), 1)]}
    if horizontal:
        room = {"r": 150 if counts else 60}
        return figure.update_layout(xaxis=values, yaxis_autorange="reversed", margin=MARGIN | room)
    return figure.update_layout(yaxis=values, margin=MARGIN | {"t": 30})


def label_side(before: float, now: float, after: float) -> str:
    """Where a label does not cover the line: above a peak, below a dip, beside a slope."""
    if before <= now >= after:
        return "top center"
    if before >= now <= after:
        return "bottom center"
    return "top right" if before > after else "top left"


def line_chart(groups: pd.DataFrame) -> go.Figure:
    rates = groups["rate"].tolist()
    before, after = [rates[0], *rates[:-1]], [*rates[1:], rates[-1]]  # neighbors of each point
    figure = go.Figure(go.Scatter(
        x=pd.to_datetime(groups["label"], format="%Y-%m"), y=rates, mode="lines+markers+text",
        line={"color": NAVY, "width": 2}, marker={"size": 9}, cliponaxis=False,
        text=[f"{rate:.2f}%" for rate in rates],
        textposition=[label_side(*near) for near in zip(before, rates, after, strict=True)],
        hovertext=hover_text(groups), hoverinfo="text",
    ))
    months = {"tickformat": "%Y-%m", "dtick": "M1", "showgrid": False}
    return figure.update_layout(xaxis=months, yaxis_visible=False, margin=MARGIN | {"l": 5, "r": 5})


# ---------- page ----------
def set_streamlit_options() -> None:
    """Keep the light look, also when the Mac is in dark mode.

    The usual place for these options is .streamlit/config.toml. They are here to keep one single file.
    """
    if config.get_option("theme.backgroundColor") != PAGE:
        for name, value in STREAMLIT_OPTIONS.items():
            config.set_option(name, value)
        st.rerun()  # the browser receives the options at the start of a run


def excel_or_stop() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load the Excel file, or say what is wrong and stop the page here."""
    if not EXCEL_FILE.exists():
        st.error(f"**{EXCEL_FILE.name} is missing.** It must be in the project root: `{EXCEL_FILE.parent}`")
        st.markdown("Create it with these commands (the data must be loaded first):")
        st.code(
            "docker compose exec api python scripts/export_excel.py\n"
            f"docker compose cp api:/app/exports/{EXCEL_FILE.name} .\n\n"
            f"# without Docker\npython scripts/export_excel.py --out {EXCEL_FILE.name}",
            language="bash",
        )
        st.stop()
    try:
        return load_excel(str(EXCEL_FILE), EXCEL_FILE.stat().st_mtime)
    except Exception as error:  # a damaged file fails in many ways: show the reason, not a traceback
        st.error(f"**{EXCEL_FILE.name} could not be read.** Export it again. The reason was:")
        st.code(f"{type(error).__name__}: {error}", language=None)
        st.stop()


def live_or_none() -> Stats | None:
    """Stats from the first API that answers. None, with a warning, when no API is running."""
    for base_url in API_URLS:
        try:
            stats = api_stats(fetch_stats(base_url))
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            continue  # nothing is running there, or it is a different server
        st.info(f"Live data from `{base_url}/stats`. It covers all appointments, so the filters are off.")
        return stats
    st.warning("The live API returned no data, so this is the Excel data. Is `docker compose up` running?")
    return None


def draw_filters(appointments: pd.DataFrame, disabled: bool) -> pd.DataFrame:
    """Draw one multiselect per filter and return the matching rows. Nothing selected = all."""
    selected = appointments
    for column, (label, field) in zip(st.columns(len(FILTERS)), FILTERS.items(), strict=True):
        options = sorted(appointments[field].unique())
        chosen = column.multiselect(label, options, placeholder="All", disabled=disabled)
        if chosen:
            selected = selected[selected[field].isin(chosen)]
    return selected


def draw_kpis(stats: Stats) -> None:
    rate = "–" if stats.rate is None else f"{stats.rate:.2f}%"
    impact, impact_note = "–", "Needs both SMS groups"
    if stats.sms_rates:
        without_sms, with_sms = stats.sms_rates
        impact = f"{with_sms - without_sms:+.2f} pp"
        impact_note = f"{without_sms:.2f}% (No SMS) -> {with_sms:.2f}% (With SMS)"

    cards = [  # label, value, note, color
        ("Finished Appointments", f"{stats.finished:,}", "Completed + no-show", NAVY),
        ("Total No-Shows", f"{stats.no_shows:,}", "Missed appointments", NAVY),
        ("Overall No-Show Rate", rate, "No-shows / finished", CORAL),
        ("SMS Impact (pp)", impact, impact_note, NAVY),
    ]
    boxes = [
        f'<div class="kpi"><div class="kpi-label">{label}</div>'
        f'<div class="kpi-value" style="color: {color}">{value}</div>'
        f'<div class="note">{html.escape(note)}</div></div>'
        for label, value, note, color in cards
    ]
    st.html(f'<div class="kpis">{"".join(boxes)}</div>')


def card(column: DeltaGenerator, key: str, title: str) -> DeltaGenerator:
    """A white card with a title. Streamlit turns the key into the CSS class st-key-card-..."""
    box = column.container(border=True, key=f"card-{key}", height="stretch")
    box.html(f'<div class="card-title">{html.escape(title)}</div>')
    return box


def chart_card(column: DeltaGenerator, key: str, title: str, figure: go.Figure, height: int) -> None:
    """A card with a chart. The look that all charts share is set here."""
    figure.update_layout(
        height=height, paper_bgcolor=CARD, plot_bgcolor=CARD, barcornerradius=4,
        hoverlabel={"bgcolor": CARD, "font": {"size": 13, "color": NAVY}},
        minreducedwidth=20,  # a narrow window makes the bars shorter, not the clinic names
        dragmode=False,  # no zoom by accident with the trackpad
    )
    figure.update_traces(textfont={"size": 14, "color": NAVY})
    figure.update_xaxes(automargin=True, tickfont={"size": 12, "color": SLATE})
    figure.update_yaxes(automargin=True, tickfont={"size": 13, "color": SLATE})
    card(column, key, title).plotly_chart(figure, config={"displayModeBar": False})


def draw_charts(stats: Stats, filtered: bool) -> None:
    left, right = st.columns([55, 45])
    by_sms = stats.by_sms.sort_values("label", ascending=False)  # Without SMS first
    sms_chart = bar_chart(by_sms, alert="Without SMS", horizontal=True, counts=True)
    chart_card(left, "sms", sms_title(stats.sms_rates), sms_chart, height=270)

    day = peak(stats.by_weekday)
    title = "No-Show Rate by Day of Week" + (f" ({day} Peak)" if day else "")
    chart_card(right, "weekday", title, bar_chart(stats.by_weekday, alert=day), height=270)

    left, middle, right = st.columns(3)
    by_clinic = stats.by_clinic.sort_values("rate", ascending=False)
    clinic = peak(by_clinic)
    # The last word is the specialty: "Al Noor Dermatology" -> "Al Noor"
    title = "No-Show Rate by Clinic" + (f" ({clinic.rsplit(' ', 1)[0]} Highest)" if clinic else "")
    chart_card(left, "clinic", title, bar_chart(by_clinic, alert=clinic, horizontal=True), height=330)
    chart_card(middle, "month", month_title(stats.by_month["label"]), line_chart(stats.by_month), height=330)

    box = card(right, "patients", "Top 10 Repeat No-Show Patients")
    table = stats.top_patients.set_axis(["Rank", "Full Name", "City", "No-Shows"], axis=1)
    box.html(table.to_html(index=False, border=0, classes="patients"))  # to_html escapes the names
    if filtered:
        box.html('<div class="note">All data: the filters do not change this table.</div>')


def main() -> None:
    st.set_page_config(page_title="MedClinic No-Show Dashboard", page_icon="🩺", layout="wide")
    set_streamlit_options()
    st.html(CSS)
    header = st.container(horizontal=True, vertical_alignment="center")
    header.html(
        '<div class="title">MedClinic | Patient No-Show Analytics Dashboard</div>'
        '<div class="note">How often patients miss their appointments, and how much SMS reminders help</div>'
    )
    appointments, top_patients = excel_or_stop()
    use_live = header.toggle("Live API", help="Read the /stats endpoints of the running API, not Excel.")
    live = live_or_none() if use_live else None

    selected = draw_filters(appointments, disabled=live is not None)
    stats = live or excel_stats(selected, top_patients)
    draw_kpis(stats)
    if stats.finished:
        draw_charts(stats, filtered=live is None and len(selected) < len(appointments))
    else:
        st.info("No finished appointments match this selection.")


if __name__ == "__main__":
    main()
