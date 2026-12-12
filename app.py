import os
import re
import time
import secrets
import smtplib
import sqlite3

from pathlib import Path
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

from flask import Flask, Response, jsonify, request, send_from_directory, session
from werkzeug.security import generate_password_hash, check_password_hash

from student_api import student_bp, init_student_tables


# ==========================================
# SCHOLARVERSE CONFIGURATION
# ==========================================

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "scholarhub.db"

# Set these as environment variables. Nothing sensitive is stored in this file.
ADMIN_PASSWORD = os.environ.get("SCHOLARHUB_ADMIN_PASSWORD", "")
SECRET_KEY = os.environ.get("SCHOLARHUB_SECRET_KEY") or secrets.token_hex(32)
ADMIN_EMAIL = os.environ.get("SCHOLARHUB_ADMIN_EMAIL", "")
SMTP_USER = os.environ.get("SCHOLARHUB_SMTP_USER", "")
SMTP_PASS = os.environ.get("SCHOLARHUB_SMTP_PASS", "")

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587

RESET_MINUTES = 30

PKT = timezone(timedelta(hours=5))

app = Flask(__name__, static_folder=None)
app.secret_key = SECRET_KEY

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=False  # Set to True once the site runs on HTTPS
)

app.register_blueprint(student_bp)


# ==========================================
# SCHOLARSHIPS
# ==========================================

DEFAULT_DEADLINES = {
    "Excellence Scholarship": "2027-03-30",
    "Future Hope Grant": "2027-04-15",
    "Athletic Achievers Award": "2027-05-10",
    "Innovation Research Fund": "2027-06-01",
    "Dean's Leadership Scholarship": "2027-07-20",
    "Community Care Bursary": "2027-08-05",
}

PROGRAMS = {
    "Business & IT",
    "Computer Science",
    "Engineering",
    "Medicine",
    "Arts & Humanities"
}

STATUS_ACTIONS = {
    "accepted",
    "interview",
    "rejected",
    "cancelled"
}

RESET_TOKENS = {}

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
TIME_RE = re.compile(r"^\d{2}:\d{2}$")


# ==========================================
# DATABASE
# ==========================================

@contextmanager
def db_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    try:
        yield conn
        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def init_db():

    with db_conn() as db:

        db.execute("""
            CREATE TABLE IF NOT EXISTS applications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                program TEXT NOT NULL,
                gpa REAL NOT NULL,
                scholarship TEXT NOT NULL,
                statement TEXT,
                submitted_at TEXT NOT NULL
            )
        """)

        existing = {
            row["name"]
            for row in db.execute("PRAGMA table_info(applications)")
        }

        new_columns = {
            "status": "TEXT NOT NULL DEFAULT 'pending'",
            "interview_date": "TEXT",
            "interview_time": "TEXT"
        }

        for column, definition in new_columns.items():
            if column not in existing:
                db.execute(
                    f"ALTER TABLE applications ADD COLUMN {column} {definition}"
                )

        db.execute("""
            CREATE TABLE IF NOT EXISTS scholarships (
                name TEXT PRIMARY KEY,
                deadline TEXT NOT NULL,
                is_open INTEGER NOT NULL DEFAULT 1
            )
        """)

        # Upgrade older databases that were created before is_open existed.
        sch_columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(scholarships)")
        }

        if "is_open" not in sch_columns:
            db.execute(
                "ALTER TABLE scholarships "
                "ADD COLUMN is_open INTEGER NOT NULL DEFAULT 1"
            )

        for name, deadline in DEFAULT_DEADLINES.items():
            db.execute(
                """
                INSERT OR IGNORE INTO scholarships
                (name, deadline, is_open)
                VALUES (?, ?, 1)
                """,
                (name, deadline)
            )

        db.execute("""
            CREATE TABLE IF NOT EXISTS admin_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        has_hash = db.execute(
            "SELECT 1 FROM admin_settings WHERE key = 'password_hash'"
        ).fetchone()

        if has_hash is None:

            if not ADMIN_PASSWORD:
                raise RuntimeError(
                    "Set the SCHOLARHUB_ADMIN_PASSWORD environment "
                    "variable before starting the app for the first time."
                )

            db.execute(
                """
                INSERT INTO admin_settings (key, value)
                VALUES ('password_hash', ?)
                """,
                (generate_password_hash(ADMIN_PASSWORD),)
            )

        # ONE-TIME PASSWORD RESET
        # Run once with SCHOLARHUB_RESET_ADMIN_PASSWORD=1, then remove it.
        if os.environ.get("SCHOLARHUB_RESET_ADMIN_PASSWORD") == "1":

            if not ADMIN_PASSWORD:
                raise RuntimeError(
                    "SCHOLARHUB_ADMIN_PASSWORD must be set to reset the password."
                )

            db.execute(
                """
                UPDATE admin_settings
                SET value = ?
                WHERE key = 'password_hash'
                """,
                (generate_password_hash(ADMIN_PASSWORD),)
            )

            print("Admin password reset successfully!")


init_db()
init_student_tables()


def get_admin_hash():

    with db_conn() as db:

        row = db.execute(
            "SELECT value FROM admin_settings WHERE key = 'password_hash'"
        ).fetchone()

    if row is None:
        raise RuntimeError("Admin password is not configured.")

    return row["value"]


def set_admin_hash(password):

    with db_conn() as db:

        db.execute(
            """
            UPDATE admin_settings
            SET value = ?
            WHERE key = 'password_hash'
            """,
            (generate_password_hash(password),)
        )


# ==========================================
# HELPERS
# ==========================================

def today_pkt():
    return datetime.now(PKT).date()


def is_admin():
    return session.get("admin") is True


def admin_required():

    if not is_admin():
        return jsonify(error="Please log in as admin first."), 401

    return None


def fmt_date(value):
    return date.fromisoformat(value).strftime("%d %B %Y")


def scholarship_list():

    today = today_pkt()

    with db_conn() as db:

        rows = db.execute(
            """
            SELECT name, deadline, is_open
            FROM scholarships
            ORDER BY deadline
            """
        ).fetchall()

    return [
        {
            "name": row["name"],
            "deadline": row["deadline"],
            "open": bool(row["is_open"])
                    and date.fromisoformat(row["deadline"]) >= today
        }
        for row in rows
    ]


def prune_reset_tokens():

    now = time.time()

    for token in list(RESET_TOKENS):

        if RESET_TOKENS[token] < now:
            RESET_TOKENS.pop(token, None)


def validate(data):

    errors = {}

    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip()
    program = str(data.get("program", "")).strip()
    scholarship = str(data.get("scholarship", "")).strip()
    statement = str(data.get("statement", "")).strip()

    try:
        gpa = float(data.get("gpa", ""))
    except (TypeError, ValueError):
        gpa = None

    if len(name) < 3:
        errors["name"] = "Name must be at least 3 characters."

    if not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address."

    if program not in PROGRAMS:
        errors["program"] = "Choose a valid program."

    if gpa is None or not 0 <= gpa <= 4:
        errors["gpa"] = "GPA must be between 0 and 4."

    if len(statement) > 2000:
        errors["statement"] = "Statement is too long."

    clean = {
        "name": name,
        "email": email,
        "program": program,
        "gpa": gpa,
        "scholarship": scholarship,
        "statement": statement
    }

    return clean, errors


# ==========================================
# EMAIL SYSTEM
# ==========================================

def send_email(to, subject, body):

    if not SMTP_USER or not SMTP_PASS:
        raise RuntimeError("Gmail SMTP settings are missing.")

    msg = EmailMessage()

    msg["Subject"] = subject
    msg["From"] = f"ScholarVerse <{SMTP_USER}>"
    msg["To"] = to

    msg.set_content(body)

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=20) as server:

        server.starttls()
        server.login(SMTP_USER, SMTP_PASS)
        server.send_message(msg)


def status_email(app_row, status):

    name = app_row["name"]
    scholarship = app_row["scholarship"]

    if status == "accepted":

        return (
            "ScholarVerse: Application accepted",
            f"Dear {name},\n\n"
            f"Congratulations! Your application for {scholarship} "
            "has been accepted.\n\n"
            "Regards,\nScholarVerse Team"
        )

    if status == "interview":

        return (
            "ScholarVerse: Interview schedule",
            f"Dear {name},\n\n"
            f"Your interview for {scholarship} is scheduled on "
            f"{fmt_date(app_row['interview_date'])} "
            f"at {app_row['interview_time']}.\n\n"
            "Regards,\nScholarVerse Team"
        )

    if status == "cancelled":

        return (
            "ScholarVerse: Interview cancelled",
            f"Dear {name},\n\n"
            f"Your interview for {scholarship} has been cancelled.\n\n"
            "Regards,\nScholarVerse Team"
        )

    return (
        "ScholarVerse: Application update",
        f"Dear {name},\n\n"
        f"Unfortunately, we cannot offer you the scholarship "
        f"{scholarship} at this time.\n\n"
        "Regards,\nScholarVerse Team"
    )


# ==========================================
# WEBSITE PAGES
# ==========================================

@app.route("/")
def index():

    return send_from_directory(BASE_DIR, "index.html")


@app.route("/admin")
def admin_page():

    return send_from_directory(BASE_DIR, "admin.html")


@app.route("/<path:filename>")
def static_files(filename):

    allowed = {
        "style.css",
        "script.js",
        "deadlines.js"
    }

    if filename in allowed:
        return send_from_directory(BASE_DIR, filename)

    return jsonify(error="Not found"), 404


# ==========================================
# STUDENT APP PAGES
# ==========================================

@app.route("/app")
def student_app():

    return send_from_directory(BASE_DIR, "app_ui.html")


@app.route("/manifest.json")
def manifest():

    return jsonify(
        name="ScholarHub",
        short_name="ScholarHub",
        start_url="/app",
        scope="/",
        display="standalone",
        background_color="#f5f5fa",
        theme_color="#4F46E5",
        icons=[{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}],
    )


@app.route("/icon.svg")
def icon():

    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
        '<rect width="512" height="512" rx="96" fill="#4F46E5"/>'
        '<text x="256" y="330" font-family="Arial" font-weight="bold" '
        'font-size="220" text-anchor="middle" fill="#ffffff">SH</text>'
        '</svg>'
    )

    return Response(svg, mimetype="image/svg+xml")


# ==========================================
# ADMIN LOGIN
# ==========================================

@app.route("/api/login", methods=["POST"])
def login():

    data = request.get_json(silent=True) or {}

    password = str(data.get("password", ""))

    if check_password_hash(get_admin_hash(), password):

        session.clear()
        session["admin"] = True

        return jsonify(message="Logged in successfully.")

    return jsonify(error="Wrong password."), 401


@app.route("/api/logout", methods=["POST"])
def logout():

    session.clear()

    return jsonify(message="Logged out.")


@app.route("/api/session")
def check_session():

    return jsonify(logged_in=is_admin())


# ==========================================
# FORGOT PASSWORD
# ==========================================

@app.route("/api/forgot-password", methods=["POST"])
def forgot_password():

    prune_reset_tokens()

    token = secrets.token_urlsafe(32)

    RESET_TOKENS[token] = time.time() + RESET_MINUTES * 60

    link = (
        request.host_url.rstrip("/")
        + "/admin?reset="
        + token
    )

    try:

        send_email(
            ADMIN_EMAIL,
            "ScholarVerse Admin Password Reset",
            f"Open this link within {RESET_MINUTES} minutes:\n\n{link}"
        )

    except Exception as error:

        RESET_TOKENS.pop(token, None)

        return jsonify(error=f"Email error: {error}"), 502

    return jsonify(message="Password reset link sent to your email.")


@app.route("/api/reset-password", methods=["POST"])
def reset_password():

    data = request.get_json(silent=True) or {}

    token = str(data.get("token", ""))
    new_password = str(data.get("new_password", ""))

    prune_reset_tokens()

    if token not in RESET_TOKENS:
        return jsonify(error="Reset link expired or invalid."), 400

    if len(new_password) < 8:
        return jsonify(error="Password must have at least 8 characters."), 400

    set_admin_hash(new_password)

    RESET_TOKENS.pop(token, None)

    return jsonify(message="Password changed successfully.")


@app.route("/api/admin/change-password", methods=["POST"])
def change_password():

    denied = admin_required()

    if denied:
        return denied

    data = request.get_json(silent=True) or {}

    old_password = str(data.get("old_password", ""))
    new_password = str(data.get("new_password", ""))

    if not check_password_hash(get_admin_hash(), old_password):
        return jsonify(error="Old password is incorrect."), 400

    if len(new_password) < 8:
        return jsonify(error="New password must have at least 8 characters."), 400

    set_admin_hash(new_password)

    return jsonify(message="Password changed successfully.")


# ==========================================
# PUBLIC SCHOLARSHIP API
# ==========================================

@app.route("/api/scholarships", methods=["GET"])
def list_scholarships():

    return jsonify(
        today=today_pkt().isoformat(),
        scholarships=scholarship_list()
    )


# ==========================================
# ADMIN SCHOLARSHIP MANAGEMENT
# ==========================================

@app.route("/api/admin/scholarships", methods=["GET"])
def admin_list_scholarships():

    denied = admin_required()

    if denied:
        return denied

    today = today_pkt()

    with db_conn() as db:

        rows = db.execute(
            """
            SELECT s.name, s.deadline, s.is_open,
                   COUNT(a.id) AS applications
            FROM scholarships s
            LEFT JOIN applications a ON a.scholarship = s.name
            GROUP BY s.name, s.deadline, s.is_open
            ORDER BY s.deadline
            """
        ).fetchall()

    items = []

    for row in rows:

        deadline = date.fromisoformat(row["deadline"])
        expired = deadline < today
        is_open = bool(row["is_open"])

        items.append({
            "name": row["name"],
            "deadline": row["deadline"],
            "is_open": is_open,
            "expired": expired,
            "open": is_open and not expired,
            "days_left": (deadline - today).days,
            "applications": row["applications"]
        })

    return jsonify(today=today.isoformat(), scholarships=items)


@app.route("/api/scholarships", methods=["POST"])
def add_scholarship():

    denied = admin_required()

    if denied:
        return denied

    data = request.get_json(silent=True) or {}

    name = str(data.get("name", "")).strip()
    deadline_raw = str(data.get("deadline", "")).strip()
    is_open = bool(data.get("is_open", True))

    if len(name) < 3:
        return jsonify(error="Scholarship name must be at least 3 characters."), 400

    try:
        deadline = date.fromisoformat(deadline_raw)
    except ValueError:
        return jsonify(error="Use YYYY-MM-DD date format."), 400

    if deadline < today_pkt():
        return jsonify(error="The deadline cannot be in the past."), 422

    try:

        with db_conn() as db:

            db.execute(
                """
                INSERT INTO scholarships (name, deadline, is_open)
                VALUES (?, ?, ?)
                """,
                (name, deadline.isoformat(), int(is_open))
            )

    except sqlite3.IntegrityError:

        return jsonify(error="A scholarship with this name already exists."), 409

    return jsonify(
        message="Scholarship added successfully.",
        name=name,
        deadline=deadline.isoformat(),
        is_open=is_open
    ), 201


# ==========================================
# STUDENT APPLICATIONS (WEBSITE FORM)
# ==========================================

@app.route("/api/apply", methods=["POST"])
def apply():

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify(error="Invalid application data."), 400

    clean, errors = validate(data)

    with db_conn() as db:

        row = db.execute(
            "SELECT deadline, is_open FROM scholarships WHERE name = ?",
            (clean["scholarship"],)
        ).fetchone()

    if row is None:

        errors["scholarship"] = "Choose a valid scholarship."

    elif not row["is_open"]:

        errors["scholarship"] = "This scholarship is not accepting applications."

    elif date.fromisoformat(row["deadline"]) < today_pkt():

        errors["scholarship"] = "Scholarship deadline has passed."

    if errors:

        return jsonify(
            error=next(iter(errors.values())),
            fields=errors
        ), 422

    submitted_at = datetime.now(PKT).isoformat(timespec="seconds")

    with db_conn() as db:

        cur = db.execute(
            """
            INSERT INTO applications
            (
                name, email, program, gpa,
                scholarship, statement, submitted_at, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (
                clean["name"],
                clean["email"],
                clean["program"],
                clean["gpa"],
                clean["scholarship"],
                clean["statement"],
                submitted_at
            )
        )

        app_id = cur.lastrowid

    return jsonify(
        message="Application received successfully.",
        id=app_id
    ), 201


# ==========================================
# ADMIN APPLICATION MANAGEMENT
# ==========================================

@app.route("/api/applications", methods=["GET"])
def list_applications():

    denied = admin_required()

    if denied:
        return denied

    with db_conn() as db:

        rows = db.execute(
            """
            SELECT *
            FROM applications
            ORDER BY submitted_at DESC
            """
        ).fetchall()

    return jsonify([dict(row) for row in rows])


@app.route("/api/applications/<int:app_id>/status", methods=["PUT"])
def update_status(app_id):

    denied = admin_required()

    if denied:
        return denied

    data = request.get_json(silent=True) or {}

    status = data.get("status")

    if status not in STATUS_ACTIONS:
        return jsonify(error="Invalid status."), 400

    with db_conn() as db:

        row = db.execute(
            "SELECT * FROM applications WHERE id = ?",
            (app_id,)
        ).fetchone()

    if row is None:
        return jsonify(error="Application not found."), 404

    info = dict(row)

    if status == "interview":

        interview_date = str(
            data.get("interview_date", "")
        ).strip()

        interview_time = str(
            data.get("interview_time", "")
        ).strip()

        try:
            parsed = date.fromisoformat(interview_date)
        except ValueError:
            return jsonify(error="Invalid interview date."), 400

        if parsed < today_pkt():
            return jsonify(error="Interview date cannot be in the past."), 422

        if not TIME_RE.match(interview_time):
            return jsonify(error="Invalid interview time."), 400

        info["interview_date"] = interview_date
        info["interview_time"] = interview_time

    subject, body = status_email(info, status)

    try:

        send_email(info["email"], subject, body)

    except Exception as error:

        return jsonify(error=f"Email error: {error}"), 502

    with db_conn() as db:

        if status == "interview":

            db.execute(
                """
                UPDATE applications
                SET status = ?, interview_date = ?, interview_time = ?
                WHERE id = ?
                """,
                (
                    status,
                    info["interview_date"],
                    info["interview_time"],
                    app_id
                )
            )

        else:

            db.execute(
                "UPDATE applications SET status = ? WHERE id = ?",
                (status, app_id)
            )

    return jsonify(message="Application status updated and email sent.")


@app.route("/api/applications/<int:app_id>", methods=["DELETE"])
def delete_application(app_id):

    denied = admin_required()

    if denied:
        return denied

    with db_conn() as db:

        cur = db.execute(
            "DELETE FROM applications WHERE id = ?",
            (app_id,)
        )

        if cur.rowcount == 0:
            return jsonify(error="Application not found."), 404

    return jsonify(message="Application deleted successfully.")


# ==========================================
# SCHOLARSHIP UPDATE (DEADLINE AND OPEN/CLOSED)
# ==========================================

@app.route("/api/scholarships/<path:name>", methods=["PUT"])
def update_scholarship(name):

    denied = admin_required()

    if denied:
        return denied

    data = request.get_json(silent=True) or {}

    with db_conn() as db:

        row = db.execute(
            "SELECT deadline, is_open FROM scholarships WHERE name = ?",
            (name,)
        ).fetchone()

    if row is None:
        return jsonify(error="Scholarship not found."), 404

    try:
        new_deadline = date.fromisoformat(
            str(data.get("deadline", row["deadline"]))
        )
    except ValueError:
        return jsonify(error="Use YYYY-MM-DD date format."), 400

    # Only block past dates when the deadline is actually being changed,
    # so an expired scholarship can still be marked open or closed.
    if new_deadline.isoformat() != row["deadline"] and new_deadline < today_pkt():
        return jsonify(error="Deadline cannot be in the past."), 422

    if "is_open" in data:
        is_open = bool(data["is_open"])
    else:
        is_open = bool(row["is_open"])

    with db_conn() as db:

        db.execute(
            """
            UPDATE scholarships
            SET deadline = ?, is_open = ?
            WHERE name = ?
            """,
            (new_deadline.isoformat(), int(is_open), name)
        )

    return jsonify(
        message="Scholarship updated successfully.",
        name=name,
        deadline=new_deadline.isoformat(),
        is_open=is_open
    )


# ==========================================
# RUN SCHOLARVERSE
# ==========================================

if __name__ == "__main__":

    print("ScholarVerse is starting...")
    print("Admin dashboard: http://127.0.0.1:5001/admin")
    print("Student app:     http://127.0.0.1:5001/app")

    app.run(
        host="127.0.0.1",
        port=5001,
        debug=False
    )