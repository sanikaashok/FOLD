import os
import re
import secrets
import uuid
from functools import wraps
from pathlib import Path

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from db import get_db
from translations import EMPLOYER_TYPES, SKILL_CATEGORIES

auth_bp = Blueprint("auth", __name__)

MOBILE_RE = re.compile(r"^[6-9]\d{9}$")


def get_csrf_token() -> str:
    """Return or create a per-session CSRF token."""
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def verify_csrf_token() -> None:
    """Abort with 400 if the submitted CSRF token does not match session."""
    submitted = request.form.get("csrf_token", "")
    expected = session.get("_csrf_token", "")
    if not expected or not secrets.compare_digest(submitted, expected):
        abort(400, description="Invalid or expired security token. Please try again.")


def login_required(role: str | None = None):
    """Decorator requiring an authenticated user and optionally a specific role."""
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.current_user is None:
                flash("Please sign in to continue.", "warning")
                return redirect(url_for("auth.login", next=request.path))
            if role and g.current_user["role"] != role:
                flash(f"This section is only available for {role.title()} accounts.", "warning")
                return redirect(url_for("portal.dashboard"))
            return view(*args, **kwargs)
        return wrapped
    return decorator


def _normalize_mobile(raw_mobile: str) -> str:
    """Strip spaces/dashes/+91 prefix from an Indian mobile number."""
    digits = re.sub(r"\D", "", raw_mobile or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def _allowed_photo(filename: str) -> bool:
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in current_app.config["ALLOWED_EXTENSIONS"]


def _save_profile_photo(file_storage) -> str | None:
    """Validate and save an uploaded profile photo, returning stored filename or None."""
    if not file_storage or not file_storage.filename:
        return None
    if not _allowed_photo(file_storage.filename):
        raise ValueError("Profile photo must be PNG, JPG, JPEG, or WEBP.")
    ext = secure_filename(file_storage.filename).rsplit(".", 1)[1].lower()
    stored_name = f"worker_{uuid.uuid4().hex[:12]}.{ext}"
    upload_dir = Path(current_app.config["UPLOAD_FOLDER"])
    upload_dir.mkdir(parents=True, exist_ok=True)
    file_storage.save(str(upload_dir / stored_name))
    return stored_name


@auth_bp.route("/login", methods=["GET", "POST"])
@auth_bp.route("/login/<role_tab>", methods=["GET", "POST"])
def login(role_tab: str = "worker"):
    """Separate Worker & Employer login flows backed by role-checked authentication."""
    if g.current_user is not None:
        return redirect(url_for("portal.dashboard"))

    active_role = "EMPLOYER" if role_tab.lower() == "employer" else "WORKER"
    form_data = {"mobile": ""}

    if request.method == "POST":
        verify_csrf_token()
        requested_role = request.form.get("role", active_role).upper()
        if requested_role not in ("WORKER", "EMPLOYER"):
            requested_role = "WORKER"
        active_role = requested_role

        mobile = _normalize_mobile(request.form.get("mobile", ""))
        password = request.form.get("password", "")
        form_data["mobile"] = request.form.get("mobile", "").strip()

        if not MOBILE_RE.match(mobile):
            flash("Enter a valid 10-digit mobile number starting with 6-9.", "error")
            return render_template("auth/login.html", active_role=active_role, form_data=form_data)

        if not password:
            flash("Please enter your password.", "error")
            return render_template("auth/login.html", active_role=active_role, form_data=form_data)

        db = get_db()
        user = db.execute("SELECT * FROM users WHERE mobile = ?", (mobile,)).fetchone()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Invalid mobile number or password.", "error")
            return render_template("auth/login.html", active_role=active_role, form_data=form_data)

        if user["role"] != requested_role:
            other_label = "Worker" if user["role"] == "WORKER" else "Employer"
            flash(
                f"This mobile number is registered as a {other_label} account. Switched to {other_label} login—please sign in again.",
                "warning",
            )
            return redirect(url_for("auth.login", role_tab=user["role"].lower()))

        session.clear()
        session["user_id"] = user["id"]
        session["user_role"] = user["role"]
        session["_csrf_token"] = secrets.token_urlsafe(32)
        flash(f"Welcome back, {user['full_name']}!", "success")

        next_url = request.args.get("next", "")
        if next_url.startswith("/") and not next_url.startswith("//"):
            return redirect(next_url)
        return redirect(url_for("portal.dashboard"))

    return render_template("auth/login.html", active_role=active_role, form_data=form_data)


@auth_bp.route("/register")
def register_choice():
    """Role selection page directing to separate Worker or Employer registration."""
    if g.current_user is not None:
        return redirect(url_for("portal.dashboard"))
    return render_template("auth/register_choice.html")


@auth_bp.route("/register/worker", methods=["GET", "POST"])
def register_worker():
    """Dedicated registration flow for daily-wage Workers."""
    if g.current_user is not None:
        return redirect(url_for("portal.dashboard"))

    form_data = {
        "full_name": "",
        "mobile": "",
        "location": "",
        "primary_skill": SKILL_CATEGORIES[0]["slug"],
        "daily_wage": "750",
    }

    if request.method == "POST":
        verify_csrf_token()
        full_name = request.form.get("full_name", "").strip()
        mobile = _normalize_mobile(request.form.get("mobile", ""))
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        location = request.form.get("location", "").strip()
        primary_skill = request.form.get("primary_skill", SKILL_CATEGORIES[0]["slug"]).strip()
        daily_wage_raw = request.form.get("daily_wage", "750").strip()

        form_data.update(
            {
                "full_name": full_name,
                "mobile": request.form.get("mobile", "").strip(),
                "location": location,
                "primary_skill": primary_skill,
                "daily_wage": daily_wage_raw,
            }
        )

        errors = []
        if len(full_name) < 2:
            errors.append("Full name must be at least 2 characters.")
        if not MOBILE_RE.match(mobile):
            errors.append("Enter a valid 10-digit mobile number starting with 6-9.")
        if len(password) < 6:
            errors.append("Password must be at least 6 characters.")
        if password != confirm_password:
            errors.append("Passwords do not match.")
        if len(location) < 2:
            errors.append("Please enter your locality or city.")

        try:
            daily_wage = max(250, min(5000, int(daily_wage_raw)))
        except ValueError:
            daily_wage = 750

        db = get_db()
        if db.execute("SELECT id FROM users WHERE mobile = ?", (mobile,)).fetchone():
            errors.append("This mobile number is already registered. Please sign in instead.")

        photo_filename = None
        if not errors:
            try:
                photo_filename = _save_profile_photo(request.files.get("profile_photo"))
            except ValueError as exc:
                errors.append(str(exc))

        if errors:
            for msg in errors:
                flash(msg, "error")
            return render_template(
                "auth/register_worker.html",
                skills=SKILL_CATEGORIES,
                form_data=form_data,
            )

        cur = db.execute(
            "INSERT INTO users (role, full_name, mobile, password_hash, location, is_verified) VALUES ('WORKER', ?, ?, ?, ?, 1)",
            (full_name, mobile, generate_password_hash(password), location),
        )
        user_id = cur.lastrowid
        db.execute(
            """INSERT INTO worker_profiles
            (user_id, primary_skill, skills_list, daily_wage, experience_years, availability, photo_filename, bio, rating, completed_jobs)
            VALUES (?, ?, ?, ?, 1, 'Available Today', ?, '', 5.0, 0)""",
            (user_id, primary_skill, primary_skill, daily_wage, photo_filename),
        )
        db.commit()

        session.clear()
        session["user_id"] = user_id
        session["user_role"] = "WORKER"
        session["_csrf_token"] = secrets.token_urlsafe(32)
        flash(f"Worker account created! Welcome to KaamSetu, {full_name}.", "success")
        return redirect(url_for("portal.dashboard"))

    return render_template(
        "auth/register_worker.html",
        skills=SKILL_CATEGORIES,
        form_data=form_data,
    )


@auth_bp.route("/register/employer", methods=["GET", "POST"])
def register_employer():
    """Dedicated registration flow for Employers."""
    if g.current_user is not None:
        return redirect(url_for("portal.dashboard"))

    form_data = {
        "full_name": "",
        "mobile": "",
        "employer_type": EMPLOYER_TYPES[0],
        "company_name": "",
        "location": "",
    }

    if request.method == "POST":
        verify_csrf_token()
        full_name = request.form.get("full_name", "").strip()
        mobile = _normalize_mobile(request.form.get("mobile", ""))
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")
        employer_type = request.form.get("employer_type", EMPLOYER_TYPES[0]).strip()
        company_name = request.form.get("company_name", "").strip()
        location = request.form.get("location", "").strip()

        form_data.update(
            {
                "full_name": full_name,
                "mobile": request.form.get("mobile", "").strip(),
                "employer_type": employer_type,
                "company_name": company_name,
                "location": location,
            }
        )

        errors = []
        if len(full_name) < 2:
            errors.append("Full name must be at least 2 characters.")
        if not MOBILE_RE.match(mobile):
            errors.append("Enter a valid 10-digit mobile number starting with 6-9.")
        if len(password) < 6:
            errors.append("Password must be at least 6 characters.")
        if password != confirm_password:
            errors.append("Passwords do not match.")
        if employer_type not in EMPLOYER_TYPES:
            errors.append("Please select a valid employer type.")
        if len(location) < 2:
            errors.append("Please enter your locality or city.")

        db = get_db()
        if db.execute("SELECT id FROM users WHERE mobile = ?", (mobile,)).fetchone():
            errors.append("This mobile number is already registered. Please sign in instead.")

        if errors:
            for msg in errors:
                flash(msg, "error")
            return render_template(
                "auth/register_employer.html",
                employer_types=EMPLOYER_TYPES,
                form_data=form_data,
            )

        cur = db.execute(
            "INSERT INTO users (role, full_name, mobile, password_hash, location, is_verified) VALUES ('EMPLOYER', ?, ?, ?, ?, 1)",
            (full_name, mobile, generate_password_hash(password), location),
        )
        user_id = cur.lastrowid
        db.execute(
            "INSERT INTO employer_profiles (user_id, employer_type, company_name, verified_badge) VALUES (?, ?, ?, 1)",
            (user_id, employer_type, company_name),
        )
        db.commit()

        session.clear()
        session["user_id"] = user_id
        session["user_role"] = "EMPLOYER"
        session["_csrf_token"] = secrets.token_urlsafe(32)
        flash(f"Employer account created! Welcome to KaamSetu, {full_name}.", "success")
        return redirect(url_for("portal.dashboard"))

    return render_template(
        "auth/register_employer.html",
        employer_types=EMPLOYER_TYPES,
        form_data=form_data,
    )


@auth_bp.route("/logout", methods=["POST"])
def logout():
    """Clear user session safely."""
    verify_csrf_token()
    lang = session.get("lang", "en")
    session.clear()
    session["lang"] = lang
    flash("You have been signed out.", "success")
    return redirect(url_for("portal.index"))
