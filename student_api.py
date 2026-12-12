import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import Blueprint, jsonify, request
from werkzeug.security import generate_password_hash, check_password_hash


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "scholarhub.db"
PKT = timezone(timedelta(hours=5))

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

PROGRAMS = {
    "Business & IT",
    "Computer Science",
    "Engineering",
    "Medicine",
    "Arts & Humanities",
}

student_bp = Blueprint("student", __name__, url_prefix="/api/student")


@contextmanager
def db():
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


def now_pkt():
    return datetime.now(PKT).isoformat(timespec="seconds")


def today_pkt():
    return datetime.now(PKT).date()


def error(message, code=400, **extra):
    return jsonify(error=message, **extra), code


def init_student_tables():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS student_tokens (
                token TEXT PRIMARY KEY,
                student_id INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(applications)")}
        if "student_id" not in columns:
            conn.execute("ALTER TABLE applications ADD COLUMN student_id INTEGER")


def create_token(student_id):
    token = secrets.token_urlsafe(32)
    with db() as conn:
        conn.execute(
            "INSERT INTO student_tokens (token, student_id, created_at) VALUES (?, ?, ?)",
            (token, student_id, now_pkt()),
        )
    return token


def bearer_token():
    header = request.headers.get("Authorization", "")
    if not header.startswith("Bearer "):
        return None
    return header[len("Bearer "):].strip()


def current_student():
    token = bearer_token()
    if not token:
        return None
    with db() as conn:
        row = conn.execute(
            """
            SELECT s.id, s.name, s.email
            FROM student_tokens t
            JOIN students s ON s.id = t.student_id
            WHERE t.token = ?
            """,
            (token,),
        ).fetchone()
    return dict(row) if row else None


def login_required(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        student = current_student()
        if student is None:
            return error("Please log in first.", 401)
        return view(student, *args, **kwargs)
    return wrapper


@student_bp.route("/register", methods=["POST"])
def register():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    if len(name) < 3:
        return error("Name must be at least 3 characters.")
    if not EMAIL_RE.match(email):
        return error("Enter a valid email address.")
    if len(password) < 8:
        return error("Password must have at least 8 characters.")

    try:
        with db() as conn:
            cur = conn.execute(
                """
                INSERT INTO students (name, email, password_hash, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (name, email, generate_password_hash(password), now_pkt()),
            )
            student_id = cur.lastrowid
    except sqlite3.IntegrityError:
        return error("An account with this email already exists.", 409)

    token = create_token(student_id)
    return jsonify(
        token=token,
        student={"id": student_id, "name": name, "email": email},
    ), 201


@student_bp.route("/login", methods=["POST"])
def login():
    data = request.get_json(silent=True) or {}
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))

    with db() as conn:
        row = conn.execute(
            "SELECT id, name, email, password_hash FROM students WHERE email = ?",
            (email,),
        ).fetchone()

    if row is None or not check_password_hash(row["password_hash"], password):
        return error("Wrong email or password.", 401)

    token = create_token(row["id"])
    return jsonify(
        token=token,
        student={"id": row["id"], "name": row["name"], "email": row["email"]},
    )


@student_bp.route("/logout", methods=["POST"])
@login_required
def logout(student):
    with db() as conn:
        conn.execute("DELETE FROM student_tokens WHERE token = ?", (bearer_token(),))
    return jsonify(message="Logged out.")


@student_bp.route("/me", methods=["GET"])
@login_required
def me(student):
    return jsonify(student)


@student_bp.route("/applications", methods=["GET"])
@login_required
def my_applications(student):
    with db() as conn:
        rows = conn.execute(
            """
            SELECT id, scholarship, program, gpa, status, submitted_at,
                   interview_date, interview_time
            FROM applications
            WHERE student_id = ?
            ORDER BY submitted_at DESC
            """,
            (student["id"],),
        ).fetchall()
    return jsonify([dict(row) for row in rows])


@student_bp.route("/applications", methods=["POST"])
@login_required
def submit_application(student):
    data = request.get_json(silent=True) or {}
    scholarship = str(data.get("scholarship", "")).strip()
    program = str(data.get("program", "")).strip()
    statement = str(data.get("statement", "")).strip()

    try:
        gpa = float(data.get("gpa", ""))
    except (TypeError, ValueError):
        gpa = None

    if program not in PROGRAMS:
        return error("Choose a valid program.", 422)
    if gpa is None or not 0 <= gpa <= 4:
        return error("GPA must be between 0 and 4.", 422)
    if len(statement) > 2000:
        return error("Statement is too long.", 422)

    with db() as conn:
        sch = conn.execute(
            "SELECT deadline, is_open FROM scholarships WHERE name = ?",
            (scholarship,),
        ).fetchone()

        if sch is None:
            return error("Choose a valid scholarship.", 422)
        if not sch["is_open"] or date.fromisoformat(sch["deadline"]) < today_pkt():
            return error("This scholarship is closed.", 422)

        already = conn.execute(
            "SELECT id FROM applications WHERE student_id = ? AND scholarship = ?",
            (student["id"], scholarship),
        ).fetchone()
        if already is not None:
            return error("You have already applied for this scholarship.", 409)

        cur = conn.execute(
            """
            INSERT INTO applications
            (name, email, program, gpa, scholarship, statement,
             submitted_at, status, student_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (
                student["name"],
                student["email"],
                program,
                gpa,
                scholarship,
                statement,
                now_pkt(),
                student["id"],
            ),
        )
        app_id = cur.lastrowid

    return jsonify(message="Application submitted.", id=app_id), 201


@student_bp.route("/applications/<int:app_id>/withdraw", methods=["POST"])
@login_required
def withdraw(student, app_id):
    with db() as conn:
        row = conn.execute(
            "SELECT status FROM applications WHERE id = ? AND student_id = ?",
            (app_id, student["id"]),
        ).fetchone()

        if row is None:
            return error("Application not found.", 404)
        if row["status"] != "pending":
            return error("Only pending applications can be withdrawn.", 422)

        conn.execute(
            "UPDATE applications SET status = 'withdrawn' WHERE id = ?",
            (app_id,),
        )

    return jsonify(message="Application withdrawn.")