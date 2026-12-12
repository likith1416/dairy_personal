"""Flask application for a lightweight, persistent personal diary."""

import json
import os
import re
import sqlite3
import sys
import hmac
import calendar as month_calendar
import secrets
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from database import get_connection, init_db, seed_demo_entries
from werkzeug.security import check_password_hash, generate_password_hash


app = Flask(__name__)
if os.environ.get("APP_ENV") == "production":
    if not os.environ.get("SECRET_KEY"):
        raise RuntimeError("Set SECRET_KEY in the production environment.")
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY", "local-development-key-change-me"),
    MAX_CONTENT_LENGTH=1_000_000,
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=(
        os.environ.get("APP_ENV") == "production"
        and os.environ.get("HTTPS_ENABLED") == "true"
    ),
)

TITLE_MAX_LENGTH = 120
DESCRIPTION_MAX_LENGTH = 20_000
MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")


@app.template_filter("dateformat")
def format_date(value, pattern="%B %d, %Y"):
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    return parsed.strftime(pattern)


@app.before_request
def load_authenticated_user():
    public_endpoints = {"login", "signup", "forgot_password", "static"}
    g.current_user = None

    user_id = session.get("user_id")
    if user_id is not None:
        with get_connection() as connection:
            user = connection.execute(
                "SELECT id, full_name, email FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        if user is None:
            session.clear()
        else:
            g.current_user = user

    if request.method == "POST":
        expected_token = session.get("csrf_token", "")
        supplied_token = request.form.get("csrf_token") or request.headers.get(
            "X-CSRF-Token", ""
        )
        if not expected_token or not hmac.compare_digest(
            expected_token, supplied_token
        ):
            if request.path.startswith("/api/"):
                return jsonify({"error": "Invalid CSRF token."}), 400
            abort(400, description="Your form expired. Please try again.")

    if request.endpoint in public_endpoints:
        return None
    if g.current_user is None:
        if request.path.startswith("/api/"):
            return jsonify({"error": "Authentication required."}), 401
        return redirect(url_for("login", next=request.full_path.rstrip("?")))
    return None


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.current_user is not None:
        return redirect(url_for("dashboard"))
    error = None
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        with get_connection() as connection:
            user = connection.execute(
                "SELECT id, full_name, email, password_hash "
                "FROM users WHERE email = ?",
                (email,),
            ).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["full_name"] = user["full_name"]
            session["csrf_token"] = secrets.token_urlsafe(32)
            session.permanent = request.form.get("remember") == "on"
            destination = request.args.get("next", "")
            parsed = urlparse(destination)
            if (
                destination.startswith("/")
                and not destination.startswith("//")
                and not parsed.netloc
            ):
                return redirect(destination)
            flash("Welcome back.", "success")
            return redirect("/dashboard")
        error = "We couldn't find an account with that email and password."
    return render_template("login.html", error=error), 401 if error else 200


@app.route("/signup", methods=["GET", "POST"])
def signup():
    if g.current_user is not None:
        return redirect(url_for("dashboard"))
    errors = []
    values = {"full_name": "", "email": ""}
    if request.method == "POST":
        values = {
            "full_name": request.form.get("full_name", "").strip(),
            "email": request.form.get("email", "").strip().lower(),
        }
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")

        if not values["full_name"]:
            errors.append("Enter your full name.")
        elif len(values["full_name"]) > 100:
            errors.append("Your name must be 100 characters or fewer.")
        if (
            len(values["email"]) > 254
            or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["email"])
        ):
            errors.append("Enter a valid email address.")
        if len(password) < 8:
            errors.append("Use a password with at least 8 characters.")
        elif len(password) > 128:
            errors.append("Password must be 128 characters or fewer.")
        if password != confirmation:
            errors.append("Your passwords do not match.")

        if not errors:
            try:
                with get_connection() as connection:
                    cursor = connection.execute(
                        "INSERT INTO users (full_name, email, password_hash) "
                        "VALUES (?, ?, ?)",
                        (
                            values["full_name"],
                            values["email"],
                            generate_password_hash(password),
                        ),
                    )
                    user_id = cursor.lastrowid
                    user_count = connection.execute(
                        "SELECT COUNT(*) FROM users"
                    ).fetchone()[0]
                    if user_count == 1:
                        connection.execute(
                            "UPDATE diary_entries SET user_id = ? "
                            "WHERE user_id IS NULL",
                            (user_id,),
                        )
            except sqlite3.IntegrityError:
                errors.append("An account with that email already exists.")
            else:
                session.clear()
                session["user_id"] = user_id
                session["full_name"] = values["full_name"]
                session["csrf_token"] = secrets.token_urlsafe(32)
                flash("Your account is ready. Welcome to My Diary!", "success")
                return redirect("/dashboard")
    return (
        render_template("signup.html", errors=errors, values=values),
        400 if errors else 200,
    )


@app.get("/forgot-password")
def forgot_password():
    return render_template("forgot_password.html")


@app.route("/logout", methods=["GET", "POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


def calendar_cells(month, entry_dates):
    month_days = month_calendar.monthrange(month.year, month.month)[1]
    leading_blanks = date(month.year, month.month, 1).weekday()
    cells = [None] * leading_blanks
    for day_number in range(1, month_days + 1):
        current = date(month.year, month.month, day_number)
        iso_date = current.isoformat()
        cells.append(
            {
                "day": day_number,
                "date": iso_date,
                "count": entry_dates.get(iso_date, 0),
                "is_today": current == date.today(),
            }
        )
    cells.extend([None] * ((7 - len(cells) % 7) % 7))
    return cells


def adjacent_month(month, offset):
    month_index = month.year * 12 + month.month - 1 + offset
    year, month_zero_based = divmod(month_index, 12)
    return date(year, month_zero_based + 1, 1).strftime("%Y-%m")


app.jinja_env.globals.update(
    calendar_cells=calendar_cells,
    calendar_prev=lambda month: adjacent_month(month, -1),
    calendar_next=lambda month: adjacent_month(month, 1),
)


def entry_values(payload):
    """Validate form or JSON input and return normalized diary fields."""
    if not hasattr(payload, "get"):
        return {}, ["Submit entry details as a form or JSON object."]
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()
    entry_date = str(payload.get("date", "")).strip()
    errors = []

    if not title:
        errors.append("Please add a title.")
    elif len(title) > TITLE_MAX_LENGTH:
        errors.append(f"Title must be {TITLE_MAX_LENGTH} characters or fewer.")
    if not description:
        errors.append("Please add some diary content.")
    elif len(description) > DESCRIPTION_MAX_LENGTH:
        errors.append(
            f"Diary content must be {DESCRIPTION_MAX_LENGTH} characters or fewer."
        )
    try:
        parsed_date = date.fromisoformat(entry_date)
    except (TypeError, ValueError):
        parsed_date = None
    if parsed_date is None:
        errors.append("Choose a valid entry date.")

    return (
        {"title": title, "description": description, "date": entry_date},
        errors,
    )


def find_entry(entry_id, user_id):
    with get_connection() as connection:
        return connection.execute(
            "SELECT * FROM diary_entries WHERE id = ? AND user_id = ?",
            (entry_id, user_id),
        ).fetchone()


def serialize_entry(row):
    """Expose diary fields only; ownership stays server-side."""
    return {
        key: row[key]
        for key in (
            "id",
            "date",
            "title",
            "description",
            "created_at",
            "updated_at",
        )
    }


def get_entries(user_id, query="", entry_date="", month=""):
    sql = "SELECT * FROM diary_entries WHERE user_id = ?"
    parameters = [user_id]
    if query:
        sql += " AND (title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')"
        escaped_query = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped_query}%"
        parameters.extend((pattern, pattern))
    if entry_date:
        sql += " AND date = ?"
        parameters.append(entry_date)
    if month:
        sql += " AND strftime('%Y-%m', date) = ?"
        parameters.append(month)
    sql += " ORDER BY date DESC, created_at DESC, id DESC"
    with get_connection() as connection:
        return connection.execute(sql, parameters).fetchall()


@app.context_processor
def shared_template_values():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_urlsafe(32)
    return {
        "today": date.today().isoformat(),
        "csrf_token": session["csrf_token"],
        "current_user": g.get("current_user"),
    }


@app.get("/")
@app.get("/dashboard")
def dashboard():
    today = date.today()
    user_id = g.current_user["id"]
    with get_connection() as connection:
        total = connection.execute(
            "SELECT COUNT(*) FROM diary_entries WHERE user_id = ?", (user_id,)
        ).fetchone()[0]
        month_total = connection.execute(
            "SELECT COUNT(*) FROM diary_entries "
            "WHERE user_id = ? AND strftime('%Y-%m', date) = ?",
            (user_id, today.strftime("%Y-%m")),
        ).fetchone()[0]
        recent = connection.execute(
            "SELECT * FROM diary_entries WHERE user_id = ? "
            "ORDER BY date DESC, created_at DESC, id DESC LIMIT 4",
            (user_id,),
        ).fetchall()
        upcoming = connection.execute(
            "SELECT date, COUNT(*) AS count FROM diary_entries "
            "WHERE user_id = ? AND date >= ? GROUP BY date ORDER BY date LIMIT 5",
            (user_id, today.isoformat()),
        ).fetchall()
    return render_template(
        "dashboard.html",
        total=total,
        month_total=month_total,
        recent=recent,
        upcoming=upcoming,
        now=datetime.now(),
    )


@app.get("/entries")
def entries():
    query = request.args.get("q", "").strip()[:200]
    entry_date = request.args.get("date", "").strip()
    month = request.args.get("month", "").strip()
    if entry_date:
        try:
            date.fromisoformat(entry_date)
        except ValueError:
            entry_date = ""
    if month and not MONTH_PATTERN.fullmatch(month):
        month = ""
    items = get_entries(
        g.current_user["id"], query=query, entry_date=entry_date, month=month
    )
    return render_template(
        "entries.html",
        entries=items,
        query=query,
        filter_date=entry_date,
        filter_month=month,
    )


@app.route("/add", methods=["GET", "POST"])
def add_entry():
    if request.method == "GET":
        return render_template("add_entry.html", form_data={"date": date.today().isoformat()})
    values, errors = entry_values(request.form)
    if errors:
        for error in errors:
            flash(error, "error")
        return render_template("add_entry.html", form_data=request.form), 400
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO diary_entries (date, title, description, user_id) "
            "VALUES (?, ?, ?, ?)",
            (values["date"], values["title"], values["description"], g.current_user["id"]),
        )
    flash("Your entry has been saved.", "success")
    return redirect(url_for("entries"))


@app.route("/edit/<int:entry_id>", methods=["GET", "POST"])
def edit_entry(entry_id):
    item = find_entry(entry_id, g.current_user["id"])
    if item is None:
        abort(404)
    if request.method == "GET":
        return render_template("edit_entry.html", entry=item, form_data=dict(item))
    values, errors = entry_values(request.form)
    if errors:
        for error in errors:
            flash(error, "error")
        return render_template(
            "edit_entry.html", entry=item, form_data=request.form
        ), 400
    with get_connection() as connection:
        cursor = connection.execute(
            """
            UPDATE diary_entries
            SET date = ?, title = ?, description = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (
                values["date"],
                values["title"],
                values["description"],
                entry_id,
                g.current_user["id"],
            ),
        )
        if cursor.rowcount == 0:
            abort(404)
    flash("Your changes have been saved.", "success")
    return redirect(url_for("view_entry", entry_id=entry_id))


@app.post("/delete/<int:entry_id>")
def delete_entry(entry_id):
    with get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM diary_entries WHERE id = ? AND user_id = ?",
            (entry_id, g.current_user["id"]),
        )
    if cursor.rowcount == 0:
        abort(404)
    flash("Entry deleted.", "success")
    return redirect(url_for("entries"))


@app.get("/entry/<int:entry_id>")
def view_entry(entry_id):
    item = find_entry(entry_id, g.current_user["id"])
    if item is None:
        abort(404)
    return render_template("view_entry.html", entry=item)


@app.get("/search")
def search():
    query = request.args.get("q", "").strip()[:200]
    entry_date = request.args.get("date", "").strip()
    month = request.args.get("month", "").strip()
    if entry_date:
        try:
            date.fromisoformat(entry_date)
        except ValueError:
            entry_date = ""
    if month and not MONTH_PATTERN.fullmatch(month):
        month = ""
    return render_template(
        "entries.html",
        entries=get_entries(
            g.current_user["id"], query=query, entry_date=entry_date, month=month
        ),
        query=query,
        filter_date=entry_date,
        filter_month=month,
    )


@app.get("/calendar")
def calendar():
    month_value = request.args.get("month", date.today().strftime("%Y-%m"))
    if not MONTH_PATTERN.fullmatch(month_value):
        month_value = date.today().strftime("%Y-%m")
    try:
        month_date = date.fromisoformat(f"{month_value}-01")
    except ValueError:
        month_date = date.today().replace(day=1)
        month_value = month_date.strftime("%Y-%m")
    with get_connection() as connection:
        dates = connection.execute(
            "SELECT date, COUNT(*) AS count FROM diary_entries "
            "WHERE user_id = ? AND strftime('%Y-%m', date) = ? GROUP BY date",
            (g.current_user["id"], month_value),
        ).fetchall()
    return render_template(
        "calendar.html",
        month=month_date,
        month_value=month_value,
        entry_dates={row["date"]: row["count"] for row in dates},
        selected_date=request.args.get("date", ""),
    )


@app.get("/settings")
def settings():
    return render_template("settings.html")


@app.get("/api/entries")
def api_entries():
    return jsonify(
        [serialize_entry(row) for row in get_entries(g.current_user["id"])]
    )


@app.post("/api/entries")
def api_create_entry():
    payload = request.get_json(silent=True) or {}
    values, errors = entry_values(payload)
    if errors:
        return jsonify({"errors": errors}), 400
    with get_connection() as connection:
        cursor = connection.execute(
            "INSERT INTO diary_entries (date, title, description, user_id) "
            "VALUES (?, ?, ?, ?)",
            (values["date"], values["title"], values["description"], g.current_user["id"]),
        )
        entry_id = cursor.lastrowid
    return jsonify(serialize_entry(find_entry(entry_id, g.current_user["id"]))), 201


@app.route("/api/entries/<int:entry_id>", methods=["GET", "PUT", "PATCH", "DELETE"])
def api_entry(entry_id):
    if request.method == "GET":
        item = find_entry(entry_id, g.current_user["id"])
        return (
            (jsonify(serialize_entry(item)), 200)
            if item
            else (jsonify({"error": "Entry not found"}), 404)
        )
    if request.method == "DELETE":
        with get_connection() as connection:
            cursor = connection.execute(
                "DELETE FROM diary_entries WHERE id = ? AND user_id = ?",
                (entry_id, g.current_user["id"]),
            )
        if cursor.rowcount == 0:
            return jsonify({"error": "Entry not found"}), 404
        return "", 204
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"errors": ["Submit entry details as a JSON object."]}), 400
    current = find_entry(entry_id, g.current_user["id"])
    if current is None:
        return jsonify({"error": "Entry not found"}), 404
    if request.method == "PATCH":
        payload = {**dict(current), **payload}
    values, errors = entry_values(payload)
    if errors:
        return jsonify({"errors": errors}), 400
    with get_connection() as connection:
        connection.execute(
            """
            UPDATE diary_entries
            SET date = ?, title = ?, description = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (
                values["date"],
                values["title"],
                values["description"],
                entry_id,
                g.current_user["id"],
            ),
        )
    return jsonify(serialize_entry(find_entry(entry_id, g.current_user["id"])))


@app.get("/export")
def export_entries():
    response = make_response(
        json.dumps(
            [dict(row) for row in get_entries(g.current_user["id"])],
            ensure_ascii=False,
            indent=2,
        )
    )
    response.headers["Content-Type"] = "application/json; charset=utf-8"
    response.headers["Content-Disposition"] = 'attachment; filename="diary-export.json"'
    return response


@app.errorhandler(404)
def page_not_found(_error):
    return render_template("404.html"), 404


@app.errorhandler(500)
def internal_error(_error):
    app.logger.exception("Unhandled server error")
    return render_template("500.html"), 500


@app.errorhandler(sqlite3.Error)
def database_error(error):
    app.logger.exception("Database operation failed: %s", error)
    if request.path.startswith("/api/"):
        return jsonify({"error": "A database error occurred."}), 500
    return render_template("500.html"), 500


init_db()

if __name__ == "__main__":
    if "--seed-demo" in sys.argv:
        print("Demo entries added." if seed_demo_entries() else "Database already contains entries; no demo data added.")
    else:
        app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
