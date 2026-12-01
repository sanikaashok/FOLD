import sqlite3
from flask import current_app, g
from werkzeug.security import generate_password_hash


def get_db() -> sqlite3.Connection:
    """Return a per-request SQLite connection with Row factory enabled."""
    if "db" not in g:
        conn = sqlite3.connect(current_app.config["DATABASE_PATH"])
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        g.db = conn
    return g.db


def close_db(exception=None) -> None:
    """Close the per-request SQLite connection if open."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _ensure_column(db: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    """Safely add a column to an existing SQLite table if missing."""
    cols = {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    """Create tables if they do not exist, migrate columns, and seed sample data if empty."""
    db = get_db()
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL CHECK (role IN ('WORKER', 'EMPLOYER')),
            full_name TEXT NOT NULL,
            mobile TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            location TEXT NOT NULL,
            is_verified INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS worker_profiles (
            user_id INTEGER PRIMARY KEY,
            primary_skill TEXT NOT NULL DEFAULT 'General Helper',
            skills_list TEXT NOT NULL DEFAULT 'General Helper',
            daily_wage INTEGER NOT NULL DEFAULT 650,
            experience_years INTEGER NOT NULL DEFAULT 2,
            availability TEXT NOT NULL DEFAULT 'Available Today',
            photo_filename TEXT,
            bio TEXT NOT NULL DEFAULT '',
            rating REAL NOT NULL DEFAULT 4.7,
            completed_jobs INTEGER NOT NULL DEFAULT 12,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS employer_profiles (
            user_id INTEGER PRIMARY KEY,
            employer_type TEXT NOT NULL DEFAULT 'Homeowner / Individual',
            company_name TEXT NOT NULL DEFAULT '',
            verified_badge INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            employer_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            skill_category TEXT NOT NULL,
            required_skills TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL,
            daily_wage INTEGER NOT NULL,
            duration TEXT NOT NULL DEFAULT '1-3 Days',
            work_date TEXT NOT NULL DEFAULT 'Immediate',
            shift_timing TEXT NOT NULL DEFAULT 'Full Day (9 AM - 6 PM)',
            workers_needed INTEGER NOT NULL DEFAULT 1,
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (employer_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,
            worker_id INTEGER NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'SHORTLISTED', 'HIRED', 'DECLINED')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE (job_id, worker_id),
            FOREIGN KEY (job_id) REFERENCES jobs (id) ON DELETE CASCADE,
            FOREIGN KEY (worker_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (id) ON DELETE CASCADE,
            FOREIGN KEY (sender_id) REFERENCES users (id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL UNIQUE,
            job_id INTEGER NOT NULL,
            worker_id INTEGER NOT NULL,
            employer_id INTEGER NOT NULL,
            agreed_daily_wage INTEGER NOT NULL,
            working_days INTEGER NOT NULL DEFAULT 1,
            expected_total INTEGER NOT NULL,
            amount_received INTEGER NOT NULL DEFAULT 0,
            remaining_amount INTEGER NOT NULL,
            payment_status TEXT NOT NULL DEFAULT 'PENDING' CHECK (payment_status IN ('PENDING', 'PARTIAL', 'PAID')),
            payment_mode TEXT NOT NULL DEFAULT 'Cash / UPI',
            notes TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (application_id) REFERENCES applications (id) ON DELETE CASCADE,
            FOREIGN KEY (job_id) REFERENCES jobs (id) ON DELETE CASCADE,
            FOREIGN KEY (worker_id) REFERENCES users (id) ON DELETE CASCADE,
            FOREIGN KEY (employer_id) REFERENCES users (id) ON DELETE CASCADE
        );
        """
    )

    # Non-destructive migrations for existing Stage 1 databases
    _ensure_column(db, "jobs", "required_skills", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(db, "jobs", "work_date", "TEXT NOT NULL DEFAULT 'Immediate'")
    _ensure_column(db, "jobs", "shift_timing", "TEXT NOT NULL DEFAULT 'Full Day (9 AM - 6 PM)'")
    db.execute("UPDATE jobs SET required_skills = skill_category WHERE required_skills = ''")

    db.commit()
    _seed_initial_data(db)
    _seed_demo_payments(db)


def _seed_initial_data(db: sqlite3.Connection) -> None:
    """Populate realistic local sample data when the database has no users."""
    count = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if count > 0:
        return

    demo_pw = generate_password_hash("Pass@123")

    workers = [
        ("Ramesh Gowda", "9845011101", "Jayanagar, Bengaluru", "Painting", "Painting, Putty & Waterproofing", 850, 6, "Available Today", "Experienced interior & exterior house painter with clean finish.", 4.9, 42),
        ("Manjunath K", "9845011102", "Whitefield, Bengaluru", "Electrical", "Electrical, Wiring, Fan & MCB Repair", 950, 8, "Available Today", "Licensed residential electrician for wiring, inverters, and fixtures.", 4.8, 56),
        ("Suresh Naik", "9845011103", "Kuvempunagar, Mysuru", "Plumbing", "Plumbing, Pipe Fitting, Tank Cleaning", 800, 5, "Available Today", "Quick leak repairs, bathroom fittings, and motor installation.", 4.7, 31),
        ("Basavaraj Patil", "9845011104", "Vidyanagar, Hubballi", "Construction & Masonry", "Construction & Masonry, Plastering, Tile Work", 900, 10, "Available Tomorrow", "Skilled mason for brickwork, plastering, and flooring repairs.", 4.9, 74),
        ("Lakshmi Devi", "9845011105", "Indiranagar, Bengaluru", "Cleaning & Maintenance", "Cleaning & Maintenance, Deep Cleaning, Garden Care", 650, 4, "Available Today", "Reliable residential and shop deep-cleaning specialist.", 4.8, 28),
        ("Imran Khan", "9845011106", "Malleshwaram, Bengaluru", "Carpentry", "Carpentry, Door Repair, Furniture Assembly", 950, 7, "Available Today", "Custom woodwork, door hinges, locks, and modular repairs.", 4.8, 39),
        ("Kiran Kumar", "9845011107", "Yelahanka, Bengaluru", "Helper & Loading", "Helper & Loading, Shifting, Site Support", 600, 3, "Available Today", "Dependable site helper for material shifting and general labor.", 4.6, 19),
        ("Venkatesh M", "9845011108", "BTM Layout, Bengaluru", "Welding & Fabrication", "Welding & Fabrication, Gate Repair, Grill Work", 1000, 9, "Available Today", "MS gate welding, window grills, and shed fabrication.", 4.9, 48),
    ]

    for name, mobile, loc, skill, skills_list, wage, exp, avail, bio, rating, done in workers:
        cur = db.execute(
            "INSERT INTO users (role, full_name, mobile, password_hash, location, is_verified) VALUES ('WORKER', ?, ?, ?, ?, 1)",
            (name, mobile, demo_pw, loc),
        )
        db.execute(
            """INSERT INTO worker_profiles
            (user_id, primary_skill, skills_list, daily_wage, experience_years, availability, bio, rating, completed_jobs)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (cur.lastrowid, skill, skills_list, wage, exp, avail, bio, rating, done),
        )

    employers = [
        ("Anand Kulkarni", "9880022201", "Jayanagar, Bengaluru", "Homeowner / Individual", "Kulkarni Residence"),
        ("Prakash Shetty", "9880022202", "Whitefield, Bengaluru", "Contractor / Builder", "Shetty Civil Works"),
        ("Meera Nair", "9880022203", "Indiranagar, Bengaluru", "Small Business / Shop", "Nair Fresh Mart"),
        ("Raghuveer Rao", "9880022204", "Kuvempunagar, Mysuru", "Contractor / Builder", "Cauvery Homes"),
    ]

    employer_ids = []
    for name, mobile, loc, emp_type, company in employers:
        cur = db.execute(
            "INSERT INTO users (role, full_name, mobile, password_hash, location, is_verified) VALUES ('EMPLOYER', ?, ?, ?, ?, 1)",
            (name, mobile, demo_pw, loc),
        )
        db.execute(
            "INSERT INTO employer_profiles (user_id, employer_type, company_name, verified_badge) VALUES (?, ?, ?, 1)",
            (cur.lastrowid, emp_type, company),
        )
        employer_ids.append(cur.lastrowid)

    jobs = [
        (employer_ids[0], "2BHK Interior Repainting (Walls & Ceiling)", "Painting", "Painting, Cleaning & Maintenance", "Jayanagar, Bengaluru", 850, "4 Days", "Immediate", "Full Day (9 AM - 6 PM)", 2, "Need two experienced painters for 2BHK apartment repainting. Paint and rollers provided at site. Same-day evening payout."),
        (employer_ids[1], "Apartment Electrical Switchboard & Wiring", "Electrical", "Electrical", "Whitefield, Bengaluru", 950, "3 Days", "Tomorrow", "Full Day (9 AM - 6 PM)", 2, "Looking for electricians to install modular switches, MCB box, and ceiling fans in new residential units."),
        (employer_ids[3], "Bathroom Pipe Leak & Tap Replacement", "Plumbing", "Plumbing", "Kuvempunagar, Mysuru", 800, "1 Day", "Immediate", "Morning (8 AM - 2 PM)", 1, "Urgent plumbing work for two bathrooms including concealed valve check and new mixer installation."),
        (employer_ids[1], "Compound Wall Brick Masonry & Plastering", "Construction & Masonry", "Construction & Masonry, Helper & Loading", "Yelahanka, Bengaluru", 920, "5 Days", "Immediate", "Full Day (9 AM - 6 PM)", 3, "Need skilled masons and site helpers for compound wall finishing. Tools available on site."),
        (employer_ids[2], "Retail Store Deep Cleaning & Shelf Setup", "Cleaning & Maintenance", "Cleaning & Maintenance, Helper & Loading", "Indiranagar, Bengaluru", 700, "2 Days", "This Weekend", "Full Day (9 AM - 6 PM)", 2, "Pre-opening deep cleaning of retail shop floor, glass front, and storage room."),
        (employer_ids[0], "Main Door Alignment & Wardrobe Hinge Repair", "Carpentry", "Carpentry", "Malleshwaram, Bengaluru", 950, "1 Day", "Immediate", "Afternoon (1 PM - 6 PM)", 1, "Teakwood main door planing, lock fitting, and 4 wardrobe soft-close hinges replacement."),
        (employer_ids[2], "Stock Unloading & Warehouse Organizing", "Helper & Loading", "Helper & Loading", "BTM Layout, Bengaluru", 650, "2 Days", "Immediate", "Full Day (9 AM - 6 PM)", 3, "Unloading packaged grocery cartons and arranging racks cleanly. Lunch and tea included."),
        (employer_ids[3], "Balcony Safety Grill Welding & Primer Coat", "Welding & Fabrication", "Welding & Fabrication, Painting", "Kuvempunagar, Mysuru", 1000, "2 Days", "Tomorrow", "Full Day (9 AM - 6 PM)", 1, "Fabricate and weld MS safety grill for first-floor balcony. Welding machine at site."),
    ]

    for emp_id, title, cat, req_skills, loc, wage, dur, wdate, shift, needed, desc in jobs:
        db.execute(
            """INSERT INTO jobs
            (employer_id, title, skill_category, required_skills, location, daily_wage, duration, work_date, shift_timing, workers_needed, description)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (emp_id, title, cat, req_skills, loc, wage, dur, wdate, shift, needed, desc),
        )

    db.commit()


def _seed_demo_payments(db: sqlite3.Connection) -> None:
    """Ensure sample applications and payment records exist for demo demonstration."""
    pay_count = db.execute("SELECT COUNT(*) FROM payments").fetchone()[0]
    if pay_count > 0:
        return

    worker = db.execute("SELECT id FROM users WHERE mobile = '9845011101'").fetchone()
    emp = db.execute("SELECT id FROM users WHERE mobile = '9880022201'").fetchone()
    if not worker or not emp:
        return

    job1 = db.execute(
        "SELECT id, daily_wage FROM jobs WHERE employer_id = ? ORDER BY id ASC LIMIT 1",
        (emp["id"],),
    ).fetchone()
    job2 = db.execute(
        "SELECT id, daily_wage FROM jobs WHERE employer_id = ? ORDER BY id DESC LIMIT 1",
        (emp["id"],),
    ).fetchone()

    if job1:
        existing_app1 = db.execute(
            "SELECT id FROM applications WHERE job_id = ? AND worker_id = ?",
            (job1["id"], worker["id"]),
        ).fetchone()
        if existing_app1:
            app1_id = existing_app1["id"]
            db.execute("UPDATE applications SET status = 'HIRED' WHERE id = ?", (app1_id,))
        else:
            cur = db.execute(
                "INSERT INTO applications (job_id, worker_id, note, status) VALUES (?, ?, ?, 'HIRED')",
                (job1["id"], worker["id"], "Available with painting rollers and drop sheets."),
            )
            app1_id = cur.lastrowid

        db.execute(
            """INSERT OR IGNORE INTO payments
            (application_id, job_id, worker_id, employer_id, agreed_daily_wage, working_days, expected_total, amount_received, remaining_amount, payment_status, payment_mode, notes)
            VALUES (?, ?, ?, ?, 850, 4, 3400, 1700, 1700, 'PARTIAL', 'UPI', 'Day 1 & Day 2 advance settled via UPI.')""",
            (app1_id, job1["id"], worker["id"], emp["id"]),
        )
        db.execute(
            "INSERT INTO messages (application_id, sender_id, body) VALUES (?, ?, ?)",
            (app1_id, emp["id"], "Please arrive by 9:00 AM at Jayanagar 4th Block. Paint materials are ready."),
        )

    if job2 and job1 and job2["id"] != job1["id"]:
        worker2 = db.execute("SELECT id FROM users WHERE mobile = '9845011106'").fetchone()
        if worker2:
            existing_app2 = db.execute(
                "SELECT id FROM applications WHERE job_id = ? AND worker_id = ?",
                (job2["id"], worker2["id"]),
            ).fetchone()
            if existing_app2:
                app2_id = existing_app2["id"]
                db.execute("UPDATE applications SET status = 'HIRED' WHERE id = ?", (app2_id,))
            else:
                cur2 = db.execute(
                    "INSERT INTO applications (job_id, worker_id, note, status) VALUES (?, ?, ?, 'HIRED')",
                    (job2["id"], worker2["id"], "Have full carpentry toolkit ready."),
                )
                app2_id = cur2.lastrowid

            db.execute(
                """INSERT OR IGNORE INTO payments
                (application_id, job_id, worker_id, employer_id, agreed_daily_wage, working_days, expected_total, amount_received, remaining_amount, payment_status, payment_mode, notes)
                VALUES (?, ?, ?, ?, 950, 1, 950, 950, 0, 'PAID', 'Cash', 'Full day wage paid upon completion.')""",
                (app2_id, job2["id"], worker2["id"], emp["id"]),
            )

    db.commit()
