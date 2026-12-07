import argparse
import hashlib
import hmac
import json
import logging
import os
import secrets
import smtplib
import sqlite3
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from functools import wraps
from getpass import getpass
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from flask import Flask, abort, g, jsonify, request, send_from_directory


ROOT = Path(__file__).resolve().parent
INSTANCE = ROOT / "instance"
DATABASE = Path(os.environ.get("JB_DATABASE", INSTANCE / "jb-village.sqlite3"))
SESSION_HOURS = 12
PASSWORD_ITERATIONS = 600_000
APPLICATION_FIELDS = ("studentNumber", "phone", "course", "studyYear", "nsfas")
APPLICATION_STATUSES = {"Submitted", "Under review", "Application approved", "Waiting list", "Declined"}
LEGACY_STATUS_LABELS = {"Approved": "Application approved", "Waitlisted": "Waiting list"}
INTAKE_YEARS = range(2027, 2036)


def load_data_key():
    configured_key = os.environ.get("JB_DATA_KEY")
    if configured_key:
        try:
            return Fernet(configured_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as error:
            raise RuntimeError("JB_DATA_KEY must be a valid Fernet key.") from error

    if os.environ.get("JB_ENV") == "production":
        raise RuntimeError("Set JB_DATA_KEY to a Fernet key stored outside the application directory.")

    INSTANCE.mkdir(parents=True, exist_ok=True)
    development_key = INSTANCE / "development-data.key"
    if not development_key.exists():
        try:
            with development_key.open("xb") as key_file:
                key_file.write(Fernet.generate_key())
        except FileExistsError:
            pass
    return Fernet(development_key.read_bytes())


def connect_db(database_path):
    connection = sqlite3.connect(database_path, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 15000")
    return connection


@contextmanager
def database_connection(database_path):
    connection = connect_db(database_path)
    try:
        yield connection
    finally:
        connection.close()


def init_db(database_path):
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    with database_connection(database_path) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email_lookup TEXT NOT NULL UNIQUE,
                email_encrypted TEXT NOT NULL,
                name_encrypted TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('applicant', 'manager')),
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
            CREATE TABLE IF NOT EXISTS applications (
                reference TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                payload_encrypted TEXT NOT NULL,
                intake_year INTEGER NOT NULL DEFAULT 2027,
                submitted_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS intake_settings (
                year INTEGER PRIMARY KEY,
                is_open INTEGER NOT NULL DEFAULT 0,
                capacity INTEGER NOT NULL DEFAULT 100,
                notice TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS login_attempts (
                attempt_key TEXT NOT NULL,
                attempted_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS login_attempts_time ON login_attempts(attempt_key, attempted_at);
            """
        )
        application_columns = {row["name"] for row in connection.execute("PRAGMA table_info(applications)")}
        if "intake_year" not in application_columns:
            connection.execute("ALTER TABLE applications ADD COLUMN intake_year INTEGER NOT NULL DEFAULT 2027")
        connection.execute("CREATE INDEX IF NOT EXISTS applications_user ON applications(user_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS applications_intake_year ON applications(intake_year)")
        for year in INTAKE_YEARS:
            connection.execute(
                "INSERT OR IGNORE INTO intake_settings (year, is_open, capacity, notice) VALUES (?, ?, 100, '')",
                (year, 1 if year == 2027 else 0),
            )
        connection.commit()


def password_hash(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password, encoded):
    try:
        algorithm, iterations, salt_hex, digest_hex = encoded.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
        return hmac.compare_digest(candidate.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DATABASE=str(DATABASE),
        DATA_CIPHER=load_data_key(),
        MANAGER_EMAILS={email.strip().lower() for email in os.environ.get("JB_MANAGER_EMAILS", "").split(",") if email.strip()},
        SMTP_HOST=os.environ.get("JB_SMTP_HOST", ""),
        SMTP_PORT=int(os.environ.get("JB_SMTP_PORT", "587")),
        SMTP_USERNAME=os.environ.get("JB_SMTP_USERNAME", ""),
        SMTP_PASSWORD=os.environ.get("JB_SMTP_PASSWORD", ""),
        SMTP_SENDER=os.environ.get("JB_SMTP_SENDER", ""),
        SMTP_USE_SSL=os.environ.get("JB_SMTP_USE_SSL") == "1",
        SMTP_STARTTLS=os.environ.get("JB_SMTP_STARTTLS", "1") == "1",
        SESSION_COOKIE_NAME="jb_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("JB_COOKIE_SECURE") == "1",
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    init_db(app.config["DATABASE"])

    def db():
        if "database" not in g:
            g.database = connect_db(app.config["DATABASE"])
        return g.database

    def encrypt(value):
        return app.config["DATA_CIPHER"].encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(value):
        return app.config["DATA_CIPHER"].decrypt(value.encode("ascii")).decode("utf-8")

    def email_lookup(email):
        return hmac.new(app.config["DATA_CIPHER"]._signing_key, email.strip().lower().encode("utf-8"), hashlib.sha256).hexdigest()

    def current_user():
        if hasattr(g, "user"):
            return g.user
        token = request.cookies.get(app.config["SESSION_COOKIE_NAME"])
        if not token:
            g.user = None
            return None
        token_hash = hashlib.sha256(token.encode("ascii", errors="ignore")).hexdigest()
        row = db().execute(
            "SELECT users.id, users.role, users.email_encrypted, users.name_encrypted "
            "FROM sessions JOIN users ON users.id = sessions.user_id "
            "WHERE sessions.token_hash = ? AND sessions.expires_at > ?",
            (token_hash, int(time.time())),
        ).fetchone()
        if row is None:
            g.user = None
            return None
        g.user = {
            "id": row["id"],
            "role": row["role"],
            "email": decrypt(row["email_encrypted"]),
            "name": decrypt(row["name_encrypted"]),
        }
        return g.user

    def api_login_required(role=None):
        def decorator(function):
            @wraps(function)
            def wrapped(*args, **kwargs):
                user = current_user()
                if user is None:
                    return jsonify(error="Please log in to continue."), 401
                if role and user["role"] != role:
                    return jsonify(error="You do not have permission to do that."), 403
                return function(*args, **kwargs)
            return wrapped
        return decorator

    def validate_same_origin():
        origin = request.headers.get("Origin")
        if origin and origin.rstrip("/").lower() != request.host_url.rstrip("/").lower():
            abort(403)

    def start_session(user_id):
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("ascii")).hexdigest()
        expires_at = int(time.time()) + SESSION_HOURS * 60 * 60
        connection = db()
        connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (int(time.time()),))
        connection.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)", (token_hash, user_id, expires_at))
        connection.commit()
        return token, expires_at

    def set_session_cookie(response, token, expires_at):
        response.set_cookie(
            app.config["SESSION_COOKIE_NAME"], token,
            httponly=True,
            secure=app.config["SESSION_COOKIE_SECURE"],
            samesite="Lax",
            max_age=max(0, expires_at - int(time.time())),
            path="/",
        )
        return response

    @app.teardown_appcontext
    def close_db(_error=None):
        connection = g.pop("database", None)
        if connection is not None:
            connection.close()

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
            "base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
        )
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    @app.get("/index.html")
    def home():
        return send_from_directory(ROOT, "index.html")

    @app.get("/app.js")
    def frontend_script():
        return send_from_directory(ROOT, "app.js", mimetype="text/javascript")

    @app.get("/theme.js")
    def theme_script():
        return send_from_directory(ROOT, "theme.js", mimetype="text/javascript")

    @app.get("/contact.js")
    def contact_script():
        return send_from_directory(ROOT, "contact.js", mimetype="text/javascript")

    @app.get("/contact")
    @app.get("/contact/")
    @app.get("/contact.html")
    def contact_page():
        return send_from_directory(ROOT, "contact.html")

    @app.get("/media/<path:filename>")
    def media_file(filename):
        return send_from_directory(ROOT / "media", filename)

    @app.get("/resvideo.mp4")
    def residence_video():
        return send_from_directory(ROOT, "resvideo.mp4", mimetype="video/mp4")

    @app.get("/<path:filename>")
    def root_asset(filename):
        public_assets = {"residence-logo.jpeg", "imagesUni.jpg", "uniMpumalanga.jpg", "unipicture.jpg", "nsfas.jpg"}
        if filename not in public_assets:
            abort(404)
        return send_from_directory(ROOT, filename)

    @app.get("/api/health")
    def health():
        return jsonify(status="ok")

    @app.post("/api/auth/signup")
    def signup():
        validate_same_origin()
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        role = str(data.get("role", "applicant"))
        if role not in {"applicant", "manager"}:
            return jsonify(error="Choose a valid account type."), 400
        if role == "manager":
            if email not in app.config["MANAGER_EMAILS"]:
                return jsonify(error="This email is not authorized for a residence manager account. Contact the administrator."), 403
        if not name or len(name) > 160 or "@" not in email or len(email) > 254:
            return jsonify(error="Enter a valid name and email address."), 400
        if len(password) < 12 or len(password) > 256:
            return jsonify(error="Use a password between 12 and 256 characters."), 400
        lookup = email_lookup(email)
        connection = db()
        try:
            cursor = connection.execute(
                "INSERT INTO users (email_lookup, email_encrypted, name_encrypted, password_hash, role, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (lookup, encrypt(email), encrypt(name), password_hash(password), role, datetime.now(timezone.utc).isoformat()),
            )
            connection.commit()
        except sqlite3.IntegrityError:
            return jsonify(error="An account with this email already exists. Please log in."), 409
        token, expires_at = start_session(cursor.lastrowid)
        response = jsonify(user={"name": name, "email": email, "role": role})
        return set_session_cookie(response, token, expires_at), 201

    @app.post("/api/auth/login")
    def login():
        validate_same_origin()
        data = request.get_json(silent=True) or {}
        email = str(data.get("email", "")).strip().lower()
        password = str(data.get("password", ""))
        attempt_key = hashlib.sha256(f"{request.remote_addr}:{email}".encode("utf-8")).hexdigest()
        connection = db()
        now = int(time.time())
        failures = connection.execute(
            "SELECT COUNT(*) AS count FROM login_attempts WHERE attempt_key = ? AND attempted_at > ?",
            (attempt_key, now - 900),
        ).fetchone()["count"]
        if failures >= 10:
            return jsonify(error="Too many sign-in attempts. Please try again in 15 minutes."), 429
        row = connection.execute("SELECT * FROM users WHERE email_lookup = ?", (email_lookup(email),)).fetchone()
        encoded_hash = row["password_hash"] if row else password_hash("not-a-real-password", b"jb-village-dummy")
        if not row or not verify_password(password, encoded_hash):
            connection.execute("INSERT INTO login_attempts (attempt_key, attempted_at) VALUES (?, ?)", (attempt_key, now))
            connection.commit()
            return jsonify(error="Email or password is incorrect."), 401
        connection.execute("DELETE FROM login_attempts WHERE attempt_key = ?", (attempt_key,))
        connection.commit()
        token, expires_at = start_session(row["id"])
        response = jsonify(user={"name": decrypt(row["name_encrypted"]), "email": decrypt(row["email_encrypted"]), "role": row["role"]})
        return set_session_cookie(response, token, expires_at)

    @app.post("/api/auth/logout")
    def logout():
        validate_same_origin()
        token = request.cookies.get(app.config["SESSION_COOKIE_NAME"])
        if token:
            db().execute("DELETE FROM sessions WHERE token_hash = ?", (hashlib.sha256(token.encode("ascii", errors="ignore")).hexdigest(),))
            db().commit()
        response = jsonify(ok=True)
        response.delete_cookie(app.config["SESSION_COOKIE_NAME"], path="/", httponly=True, secure=app.config["SESSION_COOKIE_SECURE"], samesite="Lax")
        return response

    @app.get("/api/auth/me")
    def me():
        user = current_user()
        if user is None:
            return jsonify(user=None)
        return jsonify(user={key: user[key] for key in ("name", "email", "role")})

    def intake_status(year, connection=None):
        connection = connection or db()
        settings = connection.execute("SELECT year, is_open, capacity, notice FROM intake_settings WHERE year = ?", (year,)).fetchone()
        if settings is None:
            return None
        count = connection.execute("SELECT COUNT(*) FROM applications WHERE intake_year = ?", (year,)).fetchone()[0]
        capacity_reached = count >= settings["capacity"]
        return {
            "year": year,
            "isOpen": bool(settings["is_open"]) and not capacity_reached,
            "applicationsOpen": bool(settings["is_open"]),
            "capacity": settings["capacity"],
            "applicationsCount": count,
            "capacityReached": capacity_reached,
            "notice": settings["notice"],
        }

    @app.get("/api/intakes")
    def list_intakes():
        return jsonify(intakes=[intake_status(year) for year in INTAKE_YEARS])

    @app.put("/api/intakes/<int:year>")
    @api_login_required("manager")
    def update_intake(year):
        validate_same_origin()
        if year not in INTAKE_YEARS:
            return jsonify(error="Choose an intake year from 2027 to 2035."), 400
        data = request.get_json(silent=True) or {}
        is_open = data.get("isOpen")
        capacity = data.get("capacity")
        notice = str(data.get("notice", "")).strip()
        if not isinstance(is_open, bool):
            return jsonify(error="Choose whether applications are open or closed."), 400
        if not isinstance(capacity, int) or isinstance(capacity, bool) or not 1 <= capacity <= 10000:
            return jsonify(error="Capacity must be a whole number between 1 and 10,000."), 400
        if len(notice) > 500:
            return jsonify(error="The applicant notice must be 500 characters or fewer."), 400
        connection = db()
        connection.execute(
            "UPDATE intake_settings SET is_open = ?, capacity = ?, notice = ? WHERE year = ?",
            (int(is_open), capacity, notice, year),
        )
        connection.commit()
        return jsonify(intake=intake_status(year, connection))

    @app.route("/api/applications", methods=["GET", "POST"])
    @api_login_required()
    def applications():
        user = current_user()
        connection = db()
        if request.method == "GET":
            if user["role"] == "manager":
                rows = connection.execute("SELECT * FROM applications ORDER BY submitted_at DESC").fetchall()
            else:
                rows = connection.execute("SELECT * FROM applications WHERE user_id = ? ORDER BY submitted_at DESC", (user["id"],)).fetchall()
            result = []
            for row in rows:
                payload = json.loads(decrypt(row["payload_encrypted"]))
                payload["status"] = LEGACY_STATUS_LABELS.get(payload.get("status"), payload.get("status", "Submitted"))
                if user["role"] == "manager":
                    owner = connection.execute("SELECT email_encrypted FROM users WHERE id = ?", (row["user_id"],)).fetchone()
                    payload["email"] = decrypt(owner["email_encrypted"]) if owner else "Account unavailable"
                payload.update(intakeYear=row["intake_year"], reference=row["reference"], submittedAt=row["submitted_at"])
                result.append(payload)
            return jsonify(applications=result)

        validate_same_origin()
        if user["role"] != "applicant":
            return jsonify(error="Manager accounts cannot submit applicant forms."), 403
        data = request.get_json(silent=True) or {}
        intake_year = data.get("intakeYear")
        if not isinstance(intake_year, int) or isinstance(intake_year, bool) or intake_year not in INTAKE_YEARS:
            return jsonify(error="Choose an intake year from 2027 to 2035."), 400
        payload = {key: str(data.get(key, "")).strip() for key in APPLICATION_FIELDS}
        payload["name"] = str(data.get("name", "")).strip()[:160]
        if not all(payload.get(key) for key in (*APPLICATION_FIELDS, "name")):
            return jsonify(error="Complete all required application fields."), 400
        if not data.get("consent"):
            return jsonify(error="Confirm that you are enrolled at the University of Mpumalanga."), 400
        if len(payload["studentNumber"]) > 80 or len(payload["phone"]) > 40 or len(payload["course"]) > 180:
            return jsonify(error="One or more application fields are too long."), 400
        if payload["studyYear"] not in {"1st year", "2nd year", "3rd year", "4th year", "Postgraduate"}:
            return jsonify(error="Choose a valid year of study."), 400
        if payload["nsfas"] not in {"Approved", "Applied / awaiting outcome", "Not funded"}:
            return jsonify(error="Choose a valid NSFAS funding status."), 400
        connection.execute("BEGIN IMMEDIATE")
        intake = intake_status(intake_year, connection)
        if intake["capacityReached"]:
            connection.rollback()
            notice = intake["notice"] or f"Applications for {intake_year} have reached residence capacity. Please contact the residence manager for guidance."
            return jsonify(error=notice, reason="capacity_reached"), 409
        if not intake["applicationsOpen"]:
            connection.rollback()
            notice = intake["notice"] or f"Applications for {intake_year} are closed. Please contact the residence manager for guidance."
            return jsonify(error=notice, reason="intake_closed"), 409
        duplicate = connection.execute("SELECT payload_encrypted FROM applications").fetchall()
        for existing in duplicate:
            stored = json.loads(decrypt(existing[0]))
            if stored.get("intakeYear", 2027) == intake_year and stored["studentNumber"].casefold() == payload["studentNumber"].casefold():
                connection.rollback()
                return jsonify(error="An application with this student number has already been submitted."), 409
        reference = f"JB{str(intake_year)[-2:]}-{secrets.token_hex(8).upper()}"
        submitted_at = datetime.now(timezone.utc).isoformat()
        payload.update(status="Submitted", feedback="", intakeYear=intake_year)
        connection.execute(
            "INSERT INTO applications (reference, user_id, payload_encrypted, intake_year, submitted_at) VALUES (?, ?, ?, ?, ?)",
            (reference, user["id"], encrypt(json.dumps(payload)), intake_year, submitted_at),
        )
        if intake["applicationsCount"] + 1 >= intake["capacity"]:
            connection.execute("UPDATE intake_settings SET is_open = 0 WHERE year = ?", (intake_year,))
        connection.commit()
        payload.update(reference=reference, submittedAt=submitted_at)
        return jsonify(application=payload), 201

    @app.patch("/api/applications/<reference>")
    @api_login_required("manager")
    def update_application(reference):
        validate_same_origin()
        data = request.get_json(silent=True) or {}
        status = str(data.get("status", ""))
        feedback = str(data.get("feedback", "")).strip()
        if status not in APPLICATION_STATUSES or len(feedback) > 2000:
            return jsonify(error="Choose a valid status and keep feedback under 2,000 characters."), 400
        connection = db()
        row = connection.execute("SELECT payload_encrypted, intake_year FROM applications WHERE reference = ?", (reference,)).fetchone()
        if row is None:
            return jsonify(error="Application not found."), 404
        payload = json.loads(decrypt(row["payload_encrypted"]))
        old_status = LEGACY_STATUS_LABELS.get(payload.get("status"), payload.get("status", "Submitted"))
        previous_feedback = payload.get("feedback", "")
        payload.update(status=status, feedback=feedback)
        connection.execute("UPDATE applications SET payload_encrypted = ? WHERE reference = ?", (encrypt(json.dumps(payload)), reference))
        connection.commit()
        email_status = "not_configured"
        if (status != old_status or feedback != previous_feedback) and (feedback or status != old_status):
            owner = connection.execute("SELECT email_encrypted FROM users WHERE id = (SELECT user_id FROM applications WHERE reference = ?)", (reference,)).fetchone()
            if owner:
                email_status = send_application_update_email(
                    app.config,
                    recipient=decrypt(owner["email_encrypted"]),
                    applicant_name=payload.get("name", "Applicant"),
                    reference=reference,
                    status=status,
                    feedback=feedback,
                    intake_year=row["intake_year"],
                )
        return jsonify(ok=True, emailStatus=email_status)

    @app.delete("/api/applications/<reference>")
    @api_login_required("manager")
    def delete_application(reference):
        validate_same_origin()
        connection = db()
        cursor = connection.execute("DELETE FROM applications WHERE reference = ?", (reference,))
        connection.commit()
        if cursor.rowcount == 0:
            return jsonify(error="Application not found."), 404
        return jsonify(ok=True)

    return app


def send_application_update_email(config, recipient, applicant_name, reference, status, feedback, intake_year):
    host = config.get("SMTP_HOST", "")
    sender = config.get("SMTP_SENDER", "")
    if not host or not sender:
        return "not_configured"

    message = EmailMessage()
    message["Subject"] = f"JB Student Village {intake_year} application update"
    message["From"] = sender
    message["To"] = recipient
    message.set_content(
        f"Hello {applicant_name},\n\n"
        f"There is an update to your JB Student Village application for {intake_year}.\n\n"
        f"Application reference: {reference}\n"
        f"Status: {status}\n\n"
        f"Manager feedback:\n{feedback or 'No additional feedback was provided.'}\n\n"
        "Sign in to your applicant portal to view your application.\n\n"
        "JB Student Village\nRocky's Drift, Msholozi, Mbombela"
    )

    try:
        smtp_class = smtplib.SMTP_SSL if config.get("SMTP_USE_SSL") else smtplib.SMTP
        with smtp_class(host, config.get("SMTP_PORT", 587), timeout=10) as server:
            if not config.get("SMTP_USE_SSL") and config.get("SMTP_STARTTLS", True):
                server.starttls()
            username = config.get("SMTP_USERNAME", "")
            password = config.get("SMTP_PASSWORD", "")
            if username:
                server.login(username, password)
            server.send_message(message)
        return "sent"
    except (OSError, smtplib.SMTPException):
        logging.getLogger(__name__).exception("Failed to send application update email for %s", reference)
        return "failed"


def create_manager(app, email):
    email = email.strip().lower()
    name = input("Manager full name: ").strip()
    password = getpass("Manager password (at least 12 characters): ")
    confirmation = getpass("Confirm password: ")
    if not name or "@" not in email:
        raise ValueError("Enter a valid email address and full name.")
    if len(password) < 12 or password != confirmation:
        raise ValueError("Passwords must match and contain at least 12 characters.")
    cipher = app.config["DATA_CIPHER"]
    lookup = hmac.new(cipher._signing_key, email.encode("utf-8"), hashlib.sha256).hexdigest()
    with database_connection(app.config["DATABASE"]) as connection:
        connection.execute(
            "INSERT INTO users (email_lookup, email_encrypted, name_encrypted, password_hash, role, created_at) "
            "VALUES (?, ?, ?, ?, 'manager', ?)",
            (lookup, cipher.encrypt(email.encode()).decode(), cipher.encrypt(name.encode()).decode(), password_hash(password), datetime.now(timezone.utc).isoformat()),
        )
        connection.commit()
    print("Manager account created. Keep this account private.")


def main():
    parser = argparse.ArgumentParser(description="JB Student Village application server")
    parser.add_argument("command", nargs="?", choices=("serve", "create-manager"), default="serve")
    parser.add_argument("email", nargs="?", help="Email address for create-manager")
    arguments = parser.parse_args()
    application = create_app()
    if arguments.command == "create-manager":
        if not arguments.email:
            parser.error("create-manager requires an email address")
        try:
            create_manager(application, arguments.email)
        except (ValueError, sqlite3.IntegrityError) as error:
            print(f"Could not create manager: {error}", file=sys.stderr)
            sys.exit(1)
        return

    from waitress import serve

    host = os.environ.get("JB_HOST", "127.0.0.1")
    port = int(os.environ.get("JB_PORT", "8000"))
    serve(application, host=host, port=port, threads=8)


if __name__ == "__main__":
    main()