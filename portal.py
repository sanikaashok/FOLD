import re
from flask import (
    Blueprint,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from auth import _save_profile_photo, login_required, verify_csrf_token
from db import get_db
from translations import PAYMENT_MODES, SHIFT_OPTIONS, SKILL_CATEGORIES

portal_bp = Blueprint("portal", __name__)


def _parse_days(duration_text: str) -> int:
    """Extract a sensible positive integer day count from duration strings like '4 Days'."""
    match = re.search(r"(\d+)", duration_text or "")
    if match:
        return max(1, min(90, int(match.group(1))))
    return 1


def _compute_payment_fields(agreed_daily_wage: int, working_days: int, amount_received: int) -> tuple[int, int, str]:
    """Compute expected_total, remaining_amount, and payment_status deterministically."""
    expected_total = agreed_daily_wage * working_days
    clamped_received = max(0, min(amount_received, expected_total))
    remaining_amount = max(0, expected_total - clamped_received)
    if expected_total > 0 and remaining_amount == 0:
        status = "PAID"
    elif clamped_received > 0:
        status = "PARTIAL"
    else:
        status = "PENDING"
    return expected_total, remaining_amount, status


def _extract_required_skills(form) -> tuple[str, str]:
    """Return (primary_skill_category, comma_separated_required_skills)."""
    selected = [s.strip() for s in form.getlist("required_skills") if s.strip()]
    primary = form.get("skill_category", "").strip()
    if not primary:
        primary = selected[0] if selected else SKILL_CATEGORIES[0]["slug"]
    if primary not in selected:
        selected.insert(0, primary)
    extra = form.get("extra_skills", "").strip()
    if extra:
        for item in extra.split(","):
            cleaned = item.strip()
            if cleaned and cleaned not in selected:
                selected.append(cleaned)
    return primary, ", ".join(selected)


def _worker_skill_tokens(profile_row) -> set[str]:
    """Return normalized lowercase skill tokens for deterministic skill matching."""
    if not profile_row:
        return set()
    raw = f"{profile_row['primary_skill'] or ''}, {profile_row['skills_list'] or ''}"
    return {tok.strip().lower() for tok in raw.split(",") if tok.strip()}


def _job_matches_worker(job_row, worker_tokens: set[str]) -> bool:
    """Return True if a job's category or required skills overlap with the worker's skills."""
    if not worker_tokens:
        return False
    job_raw = f"{job_row['skill_category'] or ''}, {job_row['required_skills'] or ''}".lower()
    return any(tok in job_raw for tok in worker_tokens)


@portal_bp.route("/")
def index():
    """Render the 14-section KaamSetu landing page with live skill counts."""
    db = get_db()
    rows = db.execute(
        "SELECT skill_category, COUNT(*) AS cnt FROM jobs WHERE status = 'OPEN' GROUP BY skill_category"
    ).fetchall()
    counts_map = {row["skill_category"]: row["cnt"] for row in rows}

    skills_with_counts = []
    for cat in SKILL_CATEGORIES:
        item = dict(cat)
        item["open_count"] = counts_map.get(cat["slug"], 0)
        skills_with_counts.append(item)

    recent_jobs = db.execute(
        """SELECT j.*, u.full_name AS employer_name, ep.employer_type, ep.company_name
        FROM jobs j
        JOIN users u ON u.id = j.employer_id
        LEFT JOIN employer_profiles ep ON ep.user_id = u.id
        WHERE j.status = 'OPEN'
        ORDER BY j.id DESC LIMIT 4"""
    ).fetchall()

    return render_template(
        "index.html",
        skills=skills_with_counts,
        recent_jobs=recent_jobs,
    )


@portal_bp.route("/jobs")
def find_jobs():
    """Search and filter active daily-wage jobs with deterministic skill-match badges."""
    db = get_db()
    q = request.args.get("q", "").strip()
    location = request.args.get("location", "").strip()
    skill = request.args.get("skill", "").strip()
    min_wage_raw = request.args.get("min_wage", "").strip()
    matched_only = request.args.get("matched", "").strip() == "1"

    sql = """
        SELECT j.*, u.full_name AS employer_name, u.mobile AS employer_mobile, u.is_verified AS employer_verified,
               ep.employer_type, ep.company_name
        FROM jobs j
        JOIN users u ON u.id = j.employer_id
        LEFT JOIN employer_profiles ep ON ep.user_id = u.id
        WHERE j.status = 'OPEN'
    """
    params = []

    if q:
        sql += " AND (j.title LIKE ? OR j.description LIKE ? OR j.skill_category LIKE ? OR j.required_skills LIKE ?)"
        like_q = f"%{q}%"
        params.extend([like_q, like_q, like_q, like_q])
    if location:
        sql += " AND j.location LIKE ?"
        params.append(f"%{location}%")
    if skill:
        sql += " AND (j.skill_category = ? OR j.required_skills LIKE ?)"
        params.extend([skill, f"%{skill}%"])
    if min_wage_raw.isdigit():
        sql += " AND j.daily_wage >= ?"
        params.append(int(min_wage_raw))

    sql += " ORDER BY j.id DESC"
    jobs = db.execute(sql, params).fetchall()

    applied_job_ids = set()
    matched_job_ids = set()
    if g.current_user and g.current_user["role"] == "WORKER":
        app_rows = db.execute(
            "SELECT job_id FROM applications WHERE worker_id = ?",
            (g.current_user["id"],),
        ).fetchall()
        applied_job_ids = {r["job_id"] for r in app_rows}

        wp = db.execute(
            "SELECT primary_skill, skills_list FROM worker_profiles WHERE user_id = ?",
            (g.current_user["id"],),
        ).fetchone()
        tokens = _worker_skill_tokens(wp)
        matched_job_ids = {j["id"] for j in jobs if _job_matches_worker(j, tokens)}
        if matched_only:
            jobs = [j for j in jobs if j["id"] in matched_job_ids]

    return render_template(
        "jobs.html",
        jobs=jobs,
        skills=SKILL_CATEGORIES,
        applied_job_ids=applied_job_ids,
        matched_job_ids=matched_job_ids,
        filters={
            "q": q,
            "location": location,
            "skill": skill,
            "min_wage": min_wage_raw,
            "matched": matched_only,
        },
    )


@portal_bp.route("/jobs/<int:job_id>")
def job_detail(job_id: int):
    """Detailed view for a single daily-wage job posting."""
    db = get_db()
    job = db.execute(
        """SELECT j.*, u.full_name AS employer_name, u.mobile AS employer_mobile, u.is_verified AS employer_verified,
                  ep.employer_type, ep.company_name
        FROM jobs j
        JOIN users u ON u.id = j.employer_id
        LEFT JOIN employer_profiles ep ON ep.user_id = u.id
        WHERE j.id = ?""",
        (job_id,),
    ).fetchone()
    if job is None:
        abort(404)

    existing_app = None
    is_skill_match = False
    if g.current_user and g.current_user["role"] == "WORKER":
        existing_app = db.execute(
            "SELECT * FROM applications WHERE job_id = ? AND worker_id = ?",
            (job_id, g.current_user["id"]),
        ).fetchone()
        wp = db.execute(
            "SELECT primary_skill, skills_list FROM worker_profiles WHERE user_id = ?",
            (g.current_user["id"],),
        ).fetchone()
        is_skill_match = _job_matches_worker(job, _worker_skill_tokens(wp))

    return render_template(
        "job_detail.html",
        job=job,
        existing_app=existing_app,
        is_skill_match=is_skill_match,
    )


@portal_bp.route("/jobs/<int:job_id>/apply", methods=["POST"])
@login_required(role="WORKER")
def apply_job(job_id: int):
    """Allow a signed-in Worker to apply for an open job."""
    verify_csrf_token()
    db = get_db()
    job = db.execute("SELECT * FROM jobs WHERE id = ? AND status = 'OPEN'", (job_id,)).fetchone()
    if job is None:
        flash("This job is no longer open.", "warning")
        return redirect(url_for("portal.find_jobs"))

    existing = db.execute(
        "SELECT id FROM applications WHERE job_id = ? AND worker_id = ?",
        (job_id, g.current_user["id"]),
    ).fetchone()
    if existing:
        flash("You have already applied to this job.", "warning")
        return redirect(url_for("portal.find_jobs"))

    note = request.form.get("note", "").strip()[:240]
    db.execute(
        "INSERT INTO applications (job_id, worker_id, note) VALUES (?, ?, ?)",
        (job_id, g.current_user["id"], note),
    )
    db.commit()
    flash(f"Application sent for '{job['title']}'!", "success")
    return redirect(request.referrer or url_for("portal.find_jobs"))


@portal_bp.route("/workers")
def find_workers():
    """Search and filter local skilled workers."""
    db = get_db()
    q = request.args.get("q", "").strip()
    location = request.args.get("location", "").strip()
    skill = request.args.get("skill", "").strip()
    availability = request.args.get("availability", "").strip()

    sql = """
        SELECT u.id, u.full_name, u.mobile, u.location, u.is_verified,
               wp.primary_skill, wp.skills_list, wp.daily_wage,
               wp.experience_years, wp.availability, wp.photo_filename,
               wp.bio, wp.rating, wp.completed_jobs
        FROM users u
        JOIN worker_profiles wp ON wp.user_id = u.id
        WHERE u.role = 'WORKER'
    """
    params = []

    if q:
        sql += " AND (u.full_name LIKE ? OR wp.skills_list LIKE ? OR wp.bio LIKE ?)"
        like_q = f"%{q}%"
        params.extend([like_q, like_q, like_q])
    if location:
        sql += " AND u.location LIKE ?"
        params.append(f"%{location}%")
    if skill:
        sql += " AND (wp.primary_skill = ? OR wp.skills_list LIKE ?)"
        params.extend([skill, f"%{skill}%"])
    if availability:
        sql += " AND wp.availability = ?"
        params.append(availability)

    sql += " ORDER BY wp.rating DESC, wp.completed_jobs DESC"
    workers = db.execute(sql, params).fetchall()

    return render_template(
        "workers.html",
        workers=workers,
        skills=SKILL_CATEGORIES,
        filters={"q": q, "location": location, "skill": skill, "availability": availability},
    )


@portal_bp.route("/about")
def about():
    """Render the About & Trust/Safety standards page."""
    return render_template("about.html")


@portal_bp.route("/dashboard")
@login_required()
def dashboard():
    """Role-specific dashboard for Workers and Employers."""
    db = get_db()
    user = g.current_user

    if user["role"] == "WORKER":
        profile = db.execute(
            "SELECT * FROM worker_profiles WHERE user_id = ?",
            (user["id"],),
        ).fetchone()
        applications = db.execute(
            """SELECT a.*, j.title, j.skill_category, j.required_skills, j.location, j.daily_wage, j.duration,
                      u.full_name AS employer_name, u.mobile AS employer_mobile,
                      p.payment_status, p.expected_total, p.amount_received, p.remaining_amount
            FROM applications a
            JOIN jobs j ON j.id = a.job_id
            JOIN users u ON u.id = j.employer_id
            LEFT JOIN payments p ON p.application_id = a.id
            WHERE a.worker_id = ?
            ORDER BY a.id DESC""",
            (user["id"],),
        ).fetchall()
        payment_summary = db.execute(
            """SELECT COALESCE(SUM(expected_total), 0) AS total_expected,
                      COALESCE(SUM(amount_received), 0) AS total_received,
                      COALESCE(SUM(remaining_amount), 0) AS total_remaining,
                      COUNT(*) AS record_count
            FROM payments WHERE worker_id = ?""",
            (user["id"],),
        ).fetchone()
        return render_template(
            "dashboard.html",
            profile=profile,
            applications=applications,
            payment_summary=payment_summary,
            skills=SKILL_CATEGORIES,
        )

    profile = db.execute(
        "SELECT * FROM employer_profiles WHERE user_id = ?",
        (user["id"],),
    ).fetchone()
    posted_jobs = db.execute(
        """SELECT j.*,
                  (SELECT COUNT(*) FROM applications a WHERE a.job_id = j.id) AS applicant_count
        FROM jobs j
        WHERE j.employer_id = ?
        ORDER BY j.id DESC""",
        (user["id"],),
    ).fetchall()
    applicants = db.execute(
        """SELECT a.*, j.title AS job_title, j.daily_wage AS job_wage,
                  u.full_name AS worker_name, u.mobile AS worker_mobile,
                  u.location AS worker_location, wp.primary_skill, wp.daily_wage AS expected_wage,
                  wp.experience_years, wp.rating, wp.photo_filename,
                  p.id AS payment_id, p.payment_status
        FROM applications a
        JOIN jobs j ON j.id = a.job_id
        JOIN users u ON u.id = a.worker_id
        LEFT JOIN worker_profiles wp ON wp.user_id = u.id
        LEFT JOIN payments p ON p.application_id = a.id
        WHERE j.employer_id = ?
        ORDER BY a.id DESC""",
        (user["id"],),
    ).fetchall()
    payment_summary = db.execute(
        """SELECT COALESCE(SUM(expected_total), 0) AS total_expected,
                  COALESCE(SUM(amount_received), 0) AS total_received,
                  COALESCE(SUM(remaining_amount), 0) AS total_remaining,
                  COUNT(*) AS record_count
        FROM payments WHERE employer_id = ?""",
        (user["id"],),
    ).fetchone()
    return render_template(
        "dashboard.html",
        profile=profile,
        posted_jobs=posted_jobs,
        applicants=applicants,
        payment_summary=payment_summary,
        skills=SKILL_CATEGORIES,
        shifts=SHIFT_OPTIONS,
    )


@portal_bp.route("/dashboard/worker/update", methods=["POST"])
@login_required(role="WORKER")
def update_worker_profile():
    """Update Worker skills, daily wage, location, availability, bio, and optional photo."""
    verify_csrf_token()
    db = get_db()
    location = request.form.get("location", "").strip()
    primary_skill = request.form.get("primary_skill", SKILL_CATEGORIES[0]["slug"]).strip()
    skills_list = request.form.get("skills_list", primary_skill).strip()
    availability = request.form.get("availability", "Available Today").strip()
    bio = request.form.get("bio", "").strip()[:300]

    try:
        daily_wage = max(250, min(5000, int(request.form.get("daily_wage", "750"))))
    except ValueError:
        daily_wage = 750

    try:
        experience_years = max(0, min(50, int(request.form.get("experience_years", "1"))))
    except ValueError:
        experience_years = 1

    if len(location) >= 2:
        db.execute("UPDATE users SET location = ? WHERE id = ?", (location, g.current_user["id"]))

    current_profile = db.execute(
        "SELECT photo_filename FROM worker_profiles WHERE user_id = ?",
        (g.current_user["id"],),
    ).fetchone()
    photo_filename = current_profile["photo_filename"] if current_profile else None

    try:
        new_photo = _save_profile_photo(request.files.get("profile_photo"))
        if new_photo:
            photo_filename = new_photo
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("portal.dashboard"))

    db.execute(
        """UPDATE worker_profiles
        SET primary_skill = ?, skills_list = ?, daily_wage = ?, experience_years = ?,
            availability = ?, bio = ?, photo_filename = ?
        WHERE user_id = ?""",
        (primary_skill, skills_list, daily_wage, experience_years, availability, bio, photo_filename, g.current_user["id"]),
    )
    db.commit()
    flash("Your worker profile has been updated.", "success")
    return redirect(url_for("portal.dashboard"))


@portal_bp.route("/jobs/create", methods=["POST"])
@login_required(role="EMPLOYER")
def create_job():
    """Allow an Employer to publish a new daily-wage job with required skills."""
    verify_csrf_token()
    title = request.form.get("title", "").strip()
    skill_category, required_skills = _extract_required_skills(request.form)
    location = request.form.get("location", "").strip()
    duration = request.form.get("duration", "1 Day").strip()
    work_date = request.form.get("work_date", "Immediate").strip() or "Immediate"
    shift_timing = request.form.get("shift_timing", SHIFT_OPTIONS[0]).strip()
    description = request.form.get("description", "").strip()

    try:
        daily_wage = max(250, min(10000, int(request.form.get("daily_wage", "800"))))
    except ValueError:
        daily_wage = 800

    try:
        workers_needed = max(1, min(100, int(request.form.get("workers_needed", "1"))))
    except ValueError:
        workers_needed = 1

    if len(title) < 4 or len(location) < 2 or len(description) < 10:
        flash("Please provide a clear job title, location, and brief work description.", "error")
        return redirect(url_for("portal.dashboard"))

    db = get_db()
    db.execute(
        """INSERT INTO jobs
        (employer_id, title, skill_category, required_skills, location, daily_wage, duration, work_date, shift_timing, workers_needed, description)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (g.current_user["id"], title, skill_category, required_skills, location, daily_wage, duration, work_date, shift_timing, workers_needed, description),
    )
    db.commit()
    flash("Job posted! Local workers can now view and apply.", "success")
    return redirect(url_for("portal.dashboard"))


@portal_bp.route("/jobs/<int:job_id>/edit", methods=["GET", "POST"])
@login_required(role="EMPLOYER")
def edit_job(job_id: int):
    """Allow an Employer to edit one of their existing job postings."""
    db = get_db()
    job = db.execute(
        "SELECT * FROM jobs WHERE id = ? AND employer_id = ?",
        (job_id, g.current_user["id"]),
    ).fetchone()
    if job is None:
        flash("Job not found.", "error")
        return redirect(url_for("portal.dashboard"))

    if request.method == "POST":
        verify_csrf_token()
        title = request.form.get("title", "").strip()
        skill_category, required_skills = _extract_required_skills(request.form)
        location = request.form.get("location", "").strip()
        duration = request.form.get("duration", "1 Day").strip()
        work_date = request.form.get("work_date", "Immediate").strip() or "Immediate"
        shift_timing = request.form.get("shift_timing", SHIFT_OPTIONS[0]).strip()
        description = request.form.get("description", "").strip()

        try:
            daily_wage = max(250, min(10000, int(request.form.get("daily_wage", "800"))))
        except ValueError:
            daily_wage = job["daily_wage"]

        try:
            workers_needed = max(1, min(100, int(request.form.get("workers_needed", "1"))))
        except ValueError:
            workers_needed = job["workers_needed"]

        if len(title) < 4 or len(location) < 2 or len(description) < 10:
            flash("Please provide a valid title, location, and description.", "error")
            return render_template("job_edit.html", job=job, skills=SKILL_CATEGORIES, shifts=SHIFT_OPTIONS)

        db.execute(
            """UPDATE jobs
            SET title = ?, skill_category = ?, required_skills = ?, location = ?,
                daily_wage = ?, duration = ?, work_date = ?, shift_timing = ?,
                workers_needed = ?, description = ?
            WHERE id = ? AND employer_id = ?""",
            (title, skill_category, required_skills, location, daily_wage, duration, work_date, shift_timing, workers_needed, description, job_id, g.current_user["id"]),
        )
        db.commit()
        flash("Job posting updated.", "success")
        return redirect(url_for("portal.dashboard"))

    selected_skills = {s.strip() for s in (job["required_skills"] or job["skill_category"]).split(",") if s.strip()}
    return render_template(
        "job_edit.html",
        job=job,
        selected_skills=selected_skills,
        skills=SKILL_CATEGORIES,
        shifts=SHIFT_OPTIONS,
    )


@portal_bp.route("/jobs/<int:job_id>/delete", methods=["POST"])
@login_required(role="EMPLOYER")
def delete_job(job_id: int):
    """Allow an Employer to remove a job posting."""
    verify_csrf_token()
    db = get_db()
    cur = db.execute(
        "DELETE FROM jobs WHERE id = ? AND employer_id = ?",
        (job_id, g.current_user["id"]),
    )
    db.commit()
    if cur.rowcount == 0:
        flash("Job not found.", "error")
    else:
        flash("Job posting deleted.", "success")
    return redirect(url_for("portal.dashboard"))


@portal_bp.route("/jobs/<int:job_id>/toggle", methods=["POST"])
@login_required(role="EMPLOYER")
def toggle_job_status(job_id: int):
    """Toggle an employer's job between OPEN and CLOSED."""
    verify_csrf_token()
    db = get_db()
    job = db.execute(
        "SELECT id, status FROM jobs WHERE id = ? AND employer_id = ?",
        (job_id, g.current_user["id"]),
    ).fetchone()
    if job is None:
        flash("Job not found.", "error")
        return redirect(url_for("portal.dashboard"))

    new_status = "CLOSED" if job["status"] == "OPEN" else "OPEN"
    db.execute("UPDATE jobs SET status = ? WHERE id = ?", (new_status, job_id))
    db.commit()
    flash(f"Job marked as {new_status.title()}.", "success")
    return redirect(url_for("portal.dashboard"))


@portal_bp.route("/applications/<int:app_id>/status", methods=["POST"])
@login_required(role="EMPLOYER")
def update_application_status(app_id: int):
    """Allow an Employer to shortlist, hire, or decline an applicant (auto-creates payment record on HIRED)."""
    verify_csrf_token()
    new_status = request.form.get("status", "").upper()
    if new_status not in ("SHORTLISTED", "HIRED", "DECLINED"):
        flash("Invalid status update.", "error")
        return redirect(url_for("portal.dashboard"))

    db = get_db()
    owned = db.execute(
        """SELECT a.id, a.job_id, a.worker_id, j.employer_id, j.daily_wage, j.duration
        FROM applications a
        JOIN jobs j ON j.id = a.job_id
        WHERE a.id = ? AND j.employer_id = ?""",
        (app_id, g.current_user["id"]),
    ).fetchone()
    if owned is None:
        flash("Application not found.", "error")
        return redirect(url_for("portal.dashboard"))

    db.execute("UPDATE applications SET status = ? WHERE id = ?", (new_status, app_id))

    if new_status == "HIRED":
        existing_pay = db.execute(
            "SELECT id FROM payments WHERE application_id = ?",
            (app_id,),
        ).fetchone()
        if existing_pay is None:
            days = _parse_days(owned["duration"])
            wage = owned["daily_wage"]
            expected, remaining, pay_status = _compute_payment_fields(wage, days, 0)
            db.execute(
                """INSERT INTO payments
                (application_id, job_id, worker_id, employer_id, agreed_daily_wage, working_days, expected_total, amount_received, remaining_amount, payment_status, payment_mode, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'Cash / UPI', 'Payment record initialized on hire.')""",
                (app_id, owned["job_id"], owned["worker_id"], owned["employer_id"], wage, days, expected, remaining, pay_status),
            )

    db.commit()
    flash(f"Applicant marked as {new_status.title()}.", "success")
    return redirect(url_for("portal.dashboard"))


@portal_bp.route("/applications/<int:app_id>/messages", methods=["GET", "POST"])
@login_required()
def application_messages(app_id: int):
    """Direct Worker-Employer coordination thread for a job application."""
    db = get_db()
    app_row = db.execute(
        """SELECT a.*, j.title AS job_title, j.location AS job_location, j.daily_wage, j.duration,
                  j.employer_id, emp.full_name AS employer_name, emp.mobile AS employer_mobile,
                  wrk.full_name AS worker_name, wrk.mobile AS worker_mobile
        FROM applications a
        JOIN jobs j ON j.id = a.job_id
        JOIN users emp ON emp.id = j.employer_id
        JOIN users wrk ON wrk.id = a.worker_id
        WHERE a.id = ?""",
        (app_id,),
    ).fetchone()
    if app_row is None:
        abort(404)

    uid = g.current_user["id"]
    if uid not in (app_row["worker_id"], app_row["employer_id"]):
        abort(403)

    if request.method == "POST":
        verify_csrf_token()
        body = request.form.get("body", "").strip()
        if not body:
            flash("Message cannot be empty.", "error")
        else:
            db.execute(
                "INSERT INTO messages (application_id, sender_id, body) VALUES (?, ?, ?)",
                (app_id, uid, body[:500]),
            )
            db.commit()
            flash("Message sent.", "success")
        return redirect(url_for("portal.application_messages", app_id=app_id))

    messages = db.execute(
        """SELECT m.*, u.full_name AS sender_name, u.role AS sender_role
        FROM messages m
        JOIN users u ON u.id = m.sender_id
        WHERE m.application_id = ?
        ORDER BY m.id ASC""",
        (app_id,),
    ).fetchall()

    return render_template(
        "messages.html",
        application=app_row,
        messages=messages,
    )


@portal_bp.route("/payments")
@login_required()
def payments():
    """Daily Wage & Payment Management view for Workers and Employers."""
    db = get_db()
    user = g.current_user
    status_filter = request.args.get("status", "").upper()

    if user["role"] == "WORKER":
        sql = """
            SELECT p.*, j.title AS job_title, j.location AS job_location, j.skill_category,
                   emp.full_name AS counterparty_name, emp.mobile AS counterparty_mobile,
                   ep.company_name
            FROM payments p
            JOIN jobs j ON j.id = p.job_id
            JOIN users emp ON emp.id = p.employer_id
            LEFT JOIN employer_profiles ep ON ep.user_id = emp.id
            WHERE p.worker_id = ?
        """
    else:
        sql = """
            SELECT p.*, j.title AS job_title, j.location AS job_location, j.skill_category,
                   wrk.full_name AS counterparty_name, wrk.mobile AS counterparty_mobile,
                   wp.primary_skill
            FROM payments p
            JOIN jobs j ON j.id = p.job_id
            JOIN users wrk ON wrk.id = p.worker_id
            LEFT JOIN worker_profiles wp ON wp.user_id = wrk.id
            WHERE p.employer_id = ?
        """

    params = [user["id"]]
    if status_filter in ("PENDING", "PARTIAL", "PAID"):
        sql += " AND p.payment_status = ?"
        params.append(status_filter)

    sql += " ORDER BY p.updated_at DESC, p.id DESC"
    records = db.execute(sql, params).fetchall()

    summary_col = "worker_id" if user["role"] == "WORKER" else "employer_id"
    summary = db.execute(
        f"""SELECT COALESCE(SUM(expected_total), 0) AS total_expected,
                   COALESCE(SUM(amount_received), 0) AS total_received,
                   COALESCE(SUM(remaining_amount), 0) AS total_remaining,
                   COUNT(*) AS record_count
        FROM payments WHERE {summary_col} = ?""",
        (user["id"],),
    ).fetchone()

    return render_template(
        "payments.html",
        records=records,
        summary=summary,
        status_filter=status_filter,
        payment_modes=PAYMENT_MODES,
    )


@portal_bp.route("/payments/<int:payment_id>/update", methods=["POST"])
@login_required(role="EMPLOYER")
def update_payment(payment_id: int):
    """Allow an Employer to update agreed daily wage, working days, and settled amount."""
    verify_csrf_token()
    db = get_db()
    record = db.execute(
        "SELECT * FROM payments WHERE id = ? AND employer_id = ?",
        (payment_id, g.current_user["id"]),
    ).fetchone()
    if record is None:
        flash("Payment record not found.", "error")
        return redirect(url_for("portal.payments"))

    try:
        agreed_daily_wage = max(100, min(25000, int(request.form.get("agreed_daily_wage", record["agreed_daily_wage"]))))
    except ValueError:
        agreed_daily_wage = record["agreed_daily_wage"]

    try:
        working_days = max(1, min(180, int(request.form.get("working_days", record["working_days"]))))
    except ValueError:
        working_days = record["working_days"]

    try:
        amount_received = max(0, int(request.form.get("amount_received", record["amount_received"])))
    except ValueError:
        amount_received = record["amount_received"]

    payment_mode = request.form.get("payment_mode", record["payment_mode"]).strip() or "Cash / UPI"
    if payment_mode not in PAYMENT_MODES:
        payment_mode = "Cash / UPI"
    notes = request.form.get("notes", "").strip()[:240]

    expected_total, remaining_amount, payment_status = _compute_payment_fields(
        agreed_daily_wage, working_days, amount_received
    )

    db.execute(
        """UPDATE payments
        SET agreed_daily_wage = ?, working_days = ?, expected_total = ?,
            amount_received = ?, remaining_amount = ?, payment_status = ?,
            payment_mode = ?, notes = ?, updated_at = datetime('now')
        WHERE id = ? AND employer_id = ?""",
        (
            agreed_daily_wage,
            working_days,
            expected_total,
            min(amount_received, expected_total),
            remaining_amount,
            payment_status,
            payment_mode,
            notes,
            payment_id,
            g.current_user["id"],
        ),
    )
    db.commit()
    flash(f"Payment record updated ({payment_status}).", "success")
    return redirect(url_for("portal.payments"))


@portal_bp.route("/api/lang/<lang>", methods=["POST"])
def set_language(lang: str):
    """Persist language preference ('en' or 'kn') in session."""
    if lang not in ("en", "kn"):
        lang = "en"
    session["lang"] = lang
    return jsonify({"lang": lang})
