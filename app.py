"""
ScholarHub backend.

- Serves index.html, admin.html, style.css, script.js and deadlines.js.
- GET  /api/scholarships          public list of scholarships, deadlines and open/closed status
- POST /api/apply                 public: receive and save an application
- POST /api/login                 admin login
- POST /api/logout                admin logout
- GET  /api/session               tells the admin page whether you are logged in
- GET  /api/applications          admin only
- PUT  /api/scholarships/<name>   admin only: change a deadline
- GET  /admin                     admin page (asks for the password)

Run:  py app.py   then open http://127.0.0.1:5001
"""
import hmac
import os
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory, session

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "scholarhub.db"

# Pakistan Standard Time. "Today" always comes from the server clock,
# so applicants never type a date and cannot pick the wrong year.
PKT = timezone(timedelta(hours=5), name="PKT")

# ---- ADMIN SETTINGS: change these before you go online ----
# Replace "change-me-now" with your own password, keep the quotes.
ADMIN_PASSWORD = os.environ.get("SCHOLARHUB_ADMIN_PASSWORD", "change-me-now")
# Replace the long text with any random text of 20+ characters.
SECRET_KEY = os.environ.get("SCHOLARHUB_SECRET_KEY", "replace-this-with-a-long-random-text-123456")
# ------------------------------------------------------------

app = Flask(__name__, static_folder=None)
app.secret_key = SECRET_KEY
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
PROGRAMS = {"Business & IT", "Computer Science", "Engineering", "Medicine", "Arts & Humanities"}

# Starting deadlines. After the first run they live in the database,
# where the admin page can extend them.
DEFAULT_DEADLINES = {
    "Excellence Scholarship": "2027-03-30",
    "Future Hope Grant": "2027-04-15",
    "Athletic Achievers Award": "2027-05-10",
    "Innovation Research Fund": "2027-06-01",
    "Dean's Leadership Scholarship": "2027-07-20",
    "Community Care Bursary": "2027-08-05",
}


def today_pkt():
    return datetime.now(PKT).date()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as db:
        db.execute(
            """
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
            """
        )
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS scholarships (
                name TEXT PRIMARY KEY,
                deadline TEXT NOT NULL
            )
            """
        )
        for name, deadline in DEFAULT_DEADLINES.items():
            db.execute(
                "INSERT OR IGNORE INTO scholarships (name, deadline) VALUES (?, ?)",
                (name, deadline),
            )


# Runs on every start, locally and on a hosting server.
init_db()


def is_admin():
    return session.get("admin") is True


def admin_required():
    """Returns an error response if not logged in, otherwise None."""
    if not is_admin():
        return jsonify(error="Please log in as admin first."), 401
    return None


def get_deadline(name):
    with get_db() as db:
        row = db.execute(
            "SELECT deadline FROM scholarships WHERE name = ?", (name,)
        ).fetchone()
    return date.fromisoformat(row["deadline"]) if row else None


def scholarship_list():
    today = today_pkt()
    with get_db() as db:
        rows = db.execute(
            "SELECT name, deadline FROM scholarships ORDER BY deadline"
        ).fetchall()
    return [
        {
            "name": r["name"],
            "deadline": r["deadline"],
            "open": date.fromisoformat(r["deadline"]) >= today,
        }
        for r in rows
    ]


def validate(data):
    """Server-side checks. Mirrors the rules in script.js; never trust the browser alone."""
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
    if gpa is None or not (0 <= gpa <= 4):
        errors["gpa"] = "GPA must be a number between 0 and 4."
    if len(statement) > 2000:
        errors["statement"] = "Statement must be 2000 characters or fewer."

    clean = {
        "name": name,
        "email": email,
        "program": program,
        "gpa": gpa,
        "scholarship": scholarship,
        "statement": statement,
    }
    return clean, errors


# ---------- Pages ----------

@app.route("/")
def index():
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/admin")
def admin():
    return send_from_directory(BASE_DIR, "admin.html")


@app.route("/<path:filename>")
def static_files(filename):
    # Only serve front-end files, never the Python code or database.
    if filename in {"style.css", "script.js", "deadlines.js"}:
        return send_from_directory(BASE_DIR, filename)
    return jsonify(error="Not found"), 404


# ---------- Login ----------

@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    password = str(data.get("password", ""))
    # compare_digest avoids leaking information through timing.
    if hmac.compare_digest(password.encode("utf-8"), ADMIN_PASSWORD.encode("utf-8")):
        session["admin"] = True
        return jsonify(message="Logged in.")
    return jsonify(error="Wrong password."), 401


@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify(message="Logged out.")


@app.route("/api/session", methods=["GET"])
def check_session():
    return jsonify(logged_in=is_admin())


# ---------- Public API (used by the website) ----------

@app.route("/api/scholarships", methods=["GET"])
def list_scholarships():
    return jsonify(today=today_pkt().isoformat(), scholarships=scholarship_list())


@app.route("/api/apply", methods=["POST"])
def apply():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Invalid JSON body."), 400

    clean, errors = validate(data)

    deadline = get_deadline(clean["scholarship"])
    if deadline is None:
        errors["scholarship"] = "Choose a valid scholarship."
    elif deadline < today_pkt():
        errors["scholarship"] = (
            f"This scholarship closed on {deadline.strftime('%d %b %Y')}. "
            "Please choose an open scholarship."
        )

    if errors:
        first_message = next(iter(errors.values()))
        return jsonify(error=first_message, fields=errors), 422

    submitted_at = datetime.now(PKT).isoformat(timespec="seconds")
    with get_db() as db:
        cur = db.execute(
            """
            INSERT INTO applications (name, email, program, gpa, scholarship, statement, submitted_at)
            VALUES (:name, :email, :program, :gpa, :scholarship, :statement, :submitted_at)
            """,
            {**clean, "submitted_at": submitted_at},
        )
        app_id = cur.lastrowid

    return jsonify(message="Application received.", id=app_id), 201


# ---------- Admin API (login required) ----------

@app.route("/api/applications", methods=["GET"])
def list_applications():
    denied = admin_required()
    if denied:
        return denied
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM applications ORDER BY submitted_at DESC"
        ).fetchall()
    return jsonify([dict(r) for r in rows])
@app.route("/api/applications/<int:app_id>", methods=["DELETE"])
def delete_application(app_id):
    denied = admin_required()
    if denied:
        return denied

    with get_db() as db:
        cur = db.execute(
            "DELETE FROM applications WHERE id = ?",
            (app_id,)
        )

        if cur.rowcount == 0:
            return jsonify(error="Application not found."), 404

    return jsonify(message="Application deleted successfully.")


@app.route("/api/scholarships/<path:name>", methods=["PUT"])
def update_deadline(name):
    denied = admin_required()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    try:
        new_deadline = date.fromisoformat(str(data.get("deadline", "")))
    except ValueError:
        return jsonify(error="Use a valid date in YYYY-MM-DD format."), 400

    if new_deadline < today_pkt():
        return jsonify(error="The new deadline cannot be in the past."), 422

    with get_db() as db:
        cur = db.execute(
            "UPDATE scholarships SET deadline = ? WHERE name = ?",
            (new_deadline.isoformat(), name),
        )
        if cur.rowcount == 0:
            return jsonify(error="Scholarship not found."), 404

    return jsonify(message="Deadline updated.", name=name, deadline=new_deadline.isoformat())


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5001, debug=False)  # for hosting servers
    