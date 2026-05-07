"""
Daily Operations PDF Report.
Pulls data from Cloudbeds, generates a branded PDF, and creates a Gmail draft with it attached.

# Templatized for the hotel-operator-suite. See .env.example for required environment variables.

Usage:
    .venv/bin/python3 tools/daily_report.py
    .venv/bin/python3 tools/daily_report.py --date 2026-04-07
    .venv/bin/python3 tools/daily_report.py --no-email   # PDF only, no draft
"""

import argparse
import os
import sys
from datetime import date, datetime, timedelta

from dotenv import load_dotenv
from fpdf import FPDF

sys.path.insert(0, os.path.dirname(__file__))
from cloudbeds_api import CloudbedsAPI
from create_draft_email import create_draft

load_dotenv()

PROPERTY_ID = os.getenv("PMS_PROPERTY_ID")
if not PROPERTY_ID:
    raise SystemExit("Set PMS_PROPERTY_ID in .env")

HOTEL_NAME = os.getenv("HOTEL_NAME", "your hotel")
OPERATOR_EMAIL = os.getenv("OPERATOR_EMAIL", "")
TOTAL_ROOMS = int(os.getenv("TOTAL_ROOMS", "6"))

PDF_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), ".tmp")

# Colours
DARK_BLUE = (30, 58, 95)
MEDIUM_BLUE = (52, 95, 148)
LIGHT_GREY = (240, 240, 240)
WHITE = (255, 255, 255)


def fetch_data(api, report_date):
    """Fetch all data needed for the daily report."""
    d = report_date.isoformat()
    tomorrow = (report_date + timedelta(days=1)).isoformat()
    five_days = (report_date + timedelta(days=5)).isoformat()

    checkins = api.get_reservations(
        PROPERTY_ID,
        checkInFrom=d, checkInTo=d,
        status="confirmed,not_confirmed,checked_in",
        includeGuestsDetails=1,
    )
    checkouts = api.get_reservations(
        PROPERTY_ID,
        checkOutFrom=d, checkOutTo=d,
        status="checked_in,checked_out",
        includeGuestsDetails=1,
    )
    inhouse = api.get_reservations(
        PROPERTY_ID,
        status="checked_in",
        includeGuestsDetails=1,
    )
    upcoming = api.get_reservations(
        PROPERTY_ID,
        checkInFrom=tomorrow, checkInTo=five_days,
        status="confirmed,not_confirmed",
        includeGuestsDetails=1,
    )
    housekeeping = api.get_housekeeping(PROPERTY_ID)

    return {
        "checkins": checkins.get("data", []),
        "checkouts": checkouts.get("data", []),
        "inhouse": inhouse.get("data", []),
        "upcoming": upcoming.get("data", []),
        "housekeeping": housekeeping.get("data", []),
    }


def guest_name(res):
    """Extract lead guest name from reservation."""
    guest_list = res.get("guestList", {})
    for g in guest_list.values():
        if g.get("isMainGuest"):
            first = g.get("guestFirstName", "")
            last = g.get("guestLastName", "")
            if first or last:
                return f"{first} {last}".strip()
    return res.get("guestName", "Unknown")


def room_name(res, short=False):
    """Extract room type from reservation. If short=True, abbreviate long names."""
    guest_list = res.get("guestList", {})
    name = ""
    for g in guest_list.values():
        rooms = g.get("rooms", [])
        if rooms:
            name = rooms[0].get("roomTypeName", "")
            break
    if not name:
        name = res.get("roomTypeName", "")
    if short and len(name) > 30:
        # Generic abbreviation: take first 28 chars + ellipsis.
        # Operators can override with their own ROOM_TYPE_ABBREVIATIONS env JSON
        # (key=full prefix, value=short label) if desired.
        import json as _json
        try:
            abbrevs = _json.loads(os.getenv("ROOM_TYPE_ABBREVIATIONS", "{}"))
        except Exception:
            abbrevs = {}
        for full, abbr in abbrevs.items():
            if name.startswith(full):
                return abbr
        return name[:28] + "…" if len(name) > 30 else name
    return name


def room_type_short(name):
    """Abbreviate long room type names for tight columns. Operator-overridable
    via ROOM_TYPE_ABBREVIATIONS env (JSON: {"Full Name Prefix": "Short"})."""
    import json as _json
    try:
        abbrevs = _json.loads(os.getenv("ROOM_TYPE_ABBREVIATIONS", "{}"))
    except Exception:
        abbrevs = {}
    for full, abbr in abbrevs.items():
        if name.startswith(full):
            return abbr
    return name


def guest_count(res):
    adults = int(res.get("adults", 0))
    children = int(res.get("children", 0))
    parts = [f"{adults}A"]
    if children:
        parts.append(f"{children}C")
    return " ".join(parts)


def nights(res):
    try:
        s = datetime.strptime(res["startDate"], "%Y-%m-%d")
        e = datetime.strptime(res["endDate"], "%Y-%m-%d")
        return (e - s).days
    except (KeyError, ValueError):
        return ""


class DailyReportPDF(FPDF):
    def __init__(self, report_date):
        super().__init__()
        self.report_date = report_date

    def header(self):
        self.set_fill_color(*DARK_BLUE)
        self.rect(0, 0, 210, 32, "F")
        self.set_text_color(*WHITE)
        self.set_font("Helvetica", "B", 18)
        self.set_y(8)
        self.cell(0, 8, HOTEL_NAME, align="C", new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 10)
        date_str = self.report_date.strftime("%-d %B %Y")
        self.cell(0, 6, f"Daily Operations Report  |  {date_str}", align="C", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self.ln(8)

    def footer(self):
        self.set_y(-15)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(150, 150, 150)
        self.cell(0, 10, f"Generated {datetime.now().strftime('%H:%M')}  |  Page {self.page_no()}", align="C")

    def section_title(self, title):
        self.set_font("Helvetica", "B", 12)
        self.set_text_color(*MEDIUM_BLUE)
        self.cell(0, 8, title, new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(*MEDIUM_BLUE)
        self.line(self.l_margin, self.get_y(), 200, self.get_y())
        self.ln(2)
        self.set_text_color(0, 0, 0)

    def table_header(self, widths, headers):
        self.set_font("Helvetica", "B", 9)
        self.set_fill_color(*DARK_BLUE)
        self.set_text_color(*WHITE)
        for w, h in zip(widths, headers):
            self.cell(w, 7, h, border=0, fill=True, align="C")
        self.ln()
        self.set_text_color(0, 0, 0)

    def table_row(self, widths, values, shaded=False):
        self.set_font("Helvetica", "", 9)
        if shaded:
            self.set_fill_color(*LIGHT_GREY)
        for w, v in zip(widths, values):
            self.cell(w, 6, str(v), border=0, fill=shaded)
        self.ln()

    def no_data_row(self, text="None"):
        self.set_font("Helvetica", "I", 9)
        self.set_text_color(130, 130, 130)
        self.cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self.ln(2)


def build_pdf(data, report_date):
    """Generate the PDF and return the file path."""
    pdf = DailyReportPDF(report_date)
    pdf.add_page()

    # Check-ins
    pdf.section_title("Check-ins Today")
    if data["checkins"]:
        widths = [55, 65, 20, 20, 25]
        pdf.table_header(widths, ["Guest", "Room", "Nights", "Guests", "Status"])
        for i, res in enumerate(data["checkins"]):
            status = res.get("status", "").replace("_", " ").title()
            pdf.table_row(widths, [
                guest_name(res), room_name(res, short=True), nights(res), guest_count(res), status
            ], shaded=i % 2 == 0)
    else:
        pdf.no_data_row("No check-ins today")
    pdf.ln(4)

    # Check-outs
    pdf.section_title("Check-outs Today")
    if data["checkouts"]:
        widths = [55, 65, 25, 40]
        pdf.table_header(widths, ["Guest", "Room", "Guests", "Status"])
        for i, res in enumerate(data["checkouts"]):
            status = res.get("status", "").replace("_", " ").title()
            pdf.table_row(widths, [
                guest_name(res), room_name(res, short=True), guest_count(res), status
            ], shaded=i % 2 == 0)
    else:
        pdf.no_data_row("No check-outs today")
    pdf.ln(4)

    # In-House Guests
    pdf.section_title("In-House Guests")
    if data["inhouse"]:
        widths = [50, 55, 30, 25, 25]
        pdf.table_header(widths, ["Guest", "Room", "Check-out", "Guests", "Nights Left"])
        for i, res in enumerate(data["inhouse"]):
            try:
                co = datetime.strptime(res["endDate"], "%Y-%m-%d").date()
                nights_left = (co - report_date).days
                co_str = co.strftime("%-d %b")
            except (KeyError, ValueError):
                co_str = ""
                nights_left = ""
            pdf.table_row(widths, [
                guest_name(res), room_name(res, short=True), co_str, guest_count(res), nights_left
            ], shaded=i % 2 == 0)
        # Occupancy summary
        pdf.ln(2)
        occupied = len(data["inhouse"])
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 7, f"Occupancy: {occupied}/{TOTAL_ROOMS} rooms", new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.no_data_row("No guests currently in-house")
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 7, f"Occupancy: 0/{TOTAL_ROOMS} rooms", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    # Upcoming Arrivals
    pdf.section_title("Upcoming Arrivals (Next 5 Days)")
    if data["upcoming"]:
        widths = [25, 50, 60, 25, 25]
        pdf.table_header(widths, ["Date", "Guest", "Room", "Nights", "Guests"])
        # Sort by check-in date
        sorted_upcoming = sorted(data["upcoming"], key=lambda r: r.get("startDate", ""))
        for i, res in enumerate(sorted_upcoming):
            try:
                ci_str = datetime.strptime(res["startDate"], "%Y-%m-%d").strftime("%-d %b")
            except (KeyError, ValueError):
                ci_str = ""
            pdf.table_row(widths, [
                ci_str, guest_name(res), room_name(res, short=True), nights(res), guest_count(res)
            ], shaded=i % 2 == 0)
    else:
        pdf.no_data_row("No arrivals in the next 5 days")
    pdf.ln(4)

    # Housekeeping
    pdf.section_title("Housekeeping")
    hk_data = data["housekeeping"]
    if hk_data:
        widths = [25, 65, 35, 35, 25]
        pdf.table_header(widths, ["Room", "Type", "Condition", "Status", "DND"])
        for i, room in enumerate(hk_data):
            condition = room.get("roomCondition", "").title()
            occupied = "Occupied" if room.get("roomOccupied") else "Vacant"
            dnd = "Yes" if room.get("doNotDisturb") else ""
            pdf.table_row(widths, [
                room.get("roomName", ""),
                room_type_short(room.get("roomTypeName", "")),
                condition,
                occupied,
                dnd,
            ], shaded=i % 2 == 0)
    else:
        pdf.no_data_row("No housekeeping data available")

    os.makedirs(PDF_DIR, exist_ok=True)
    pdf_path = os.path.join(PDF_DIR, f"daily_report_{report_date.isoformat()}.pdf")
    pdf.output(pdf_path)
    return pdf_path


def build_html_summary(data, report_date):
    """Build a brief HTML email body summarising the day."""
    date_str = report_date.strftime("%-d %B %Y")
    checkins = len(data["checkins"])
    checkouts = len(data["checkouts"])
    inhouse = len(data["inhouse"])
    upcoming = len(data["upcoming"])

    rows = []
    if data["checkins"]:
        names = ", ".join(guest_name(r) for r in data["checkins"])
        rows.append(f"<tr><td><b>Check-ins</b></td><td>{checkins} ({names})</td></tr>")
    else:
        rows.append("<tr><td><b>Check-ins</b></td><td>None</td></tr>")

    if data["checkouts"]:
        names = ", ".join(guest_name(r) for r in data["checkouts"])
        rows.append(f"<tr><td><b>Check-outs</b></td><td>{checkouts} ({names})</td></tr>")
    else:
        rows.append("<tr><td><b>Check-outs</b></td><td>None</td></tr>")

    rows.append(f"<tr><td><b>In-house</b></td><td>{inhouse}/{TOTAL_ROOMS} rooms occupied</td></tr>")
    rows.append(f"<tr><td><b>Upcoming (5 days)</b></td><td>{upcoming} arrival(s)</td></tr>")

    table = "\n".join(rows)
    return f"""<div style="font-family: Arial, sans-serif; max-width: 500px;">
<h2 style="color: #1e3a5f;">Daily Report {date_str}</h2>
<table style="border-collapse: collapse; width: 100%;">
{table}
</table>
<p style="color: #888; font-size: 12px; margin-top: 16px;">Full report attached as PDF.</p>
</div>"""


def main():
    parser = argparse.ArgumentParser(description="Generate daily operations PDF report")
    parser.add_argument("--date", type=date.fromisoformat, default=date.today(),
                        help="Report date (YYYY-MM-DD, default: today)")
    parser.add_argument("--no-email", action="store_true",
                        help="Generate PDF only, don't create email draft")
    args = parser.parse_args()

    report_date = args.date
    print(f"Generating daily report for {report_date.isoformat()}...")

    api = CloudbedsAPI()
    data = fetch_data(api, report_date)

    print(f"  Check-ins:  {len(data['checkins'])}")
    print(f"  Check-outs: {len(data['checkouts'])}")
    print(f"  In-house:   {len(data['inhouse'])}")
    print(f"  Upcoming:   {len(data['upcoming'])}")
    print(f"  HK rooms:   {len(data['housekeeping'])}")

    pdf_path = build_pdf(data, report_date)
    print(f"\nPDF saved: {pdf_path}")

    if args.no_email:
        return

    if not OPERATOR_EMAIL:
        print("\nWarning: OPERATOR_EMAIL not set in .env — skipping email draft.")
        print("PDF generated successfully but no Gmail draft created.")
        return

    date_str = report_date.strftime("%-d %B %Y")
    subject = f"{HOTEL_NAME} - Daily Report - {date_str}"
    html_body = build_html_summary(data, report_date)

    draft_id = create_draft(
        account="primary",
        to_email=OPERATOR_EMAIL,
        subject=subject,
        body=html_body,
        is_html=True,
        attachments=[pdf_path],
    )

    print(f"\nDraft ready to send. Draft ID: {draft_id}")
    print("Review in your primary inbox before sending.")


if __name__ == "__main__":
    main()
