import io
import os
import re
import tempfile
import unittest
from pathlib import Path

from app import create_app


def extract_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match, "CSRF token not found in HTML"
    return match.group(1)


class KaamSetuTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.tmp_dir.name, "test.db")
        upload_dir = os.path.join(self.tmp_dir.name, "uploads")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": db_path,
                "UPLOAD_FOLDER": upload_dir,
            }
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_landing_page_and_bilingual_switch(self) -> None:
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        body = res.get_data(as_text=True)
        self.assertIn("Find Work Near You. Find Workers You Can Trust.", body)
        self.assertIn("Connecting local workers and employers through skills, opportunities and trust.", body)
        self.assertIn("Browse Jobs by Skills", body)
        self.assertIn("Worker Benefits", body)
        self.assertIn("Employer Benefits", body)

        lang_res = self.client.post("/api/lang/kn")
        self.assertEqual(lang_res.status_code, 200)
        kn_res = self.client.get("/")
        self.assertIn("ನಿಮ್ಮ ಹತ್ತಿರದಲ್ಲೇ ಕೆಲಸ ಹುಡುಕಿ", kn_res.get_data(as_text=True))

    def test_worker_register_photo_and_apply_flow(self) -> None:
        reg_page = self.client.get("/register/worker")
        self.assertEqual(reg_page.status_code, 200)
        csrf = extract_csrf(reg_page.get_data(as_text=True))

        fake_png = (io.BytesIO(b"\x89PNG\r\n\x1a\nfake"), "avatar.png")
        res = self.client.post(
            "/register/worker",
            data={
                "csrf_token": csrf,
                "full_name": "Arjun Shetty",
                "mobile": "9845099999",
                "location": "Koramangala, Bengaluru",
                "primary_skill": "Plumbing",
                "daily_wage": "850",
                "password": "secret123",
                "confirm_password": "secret123",
                "profile_photo": fake_png,
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("Arjun Shetty", html)
        self.assertIn("WORKER ACCOUNT", html)

        uploads = list(Path(self.app.config["UPLOAD_FOLDER"]).glob("worker_*.png"))
        self.assertEqual(len(uploads), 1)

        # Skill match filter on /jobs
        matched_jobs = self.client.get("/jobs?matched=1")
        self.assertEqual(matched_jobs.status_code, 200)
        self.assertIn("Bathroom Pipe Leak &amp; Tap Replacement", matched_jobs.get_data(as_text=True))

        # Apply to job #1
        jobs_page = self.client.get("/jobs?skill=Painting")
        self.assertEqual(jobs_page.status_code, 200)
        csrf_jobs = extract_csrf(jobs_page.get_data(as_text=True))
        apply_res = self.client.post(
            "/jobs/1/apply",
            data={"csrf_token": csrf_jobs, "note": "Ready to start tomorrow"},
            follow_redirects=True,
        )
        self.assertEqual(apply_res.status_code, 200)
        self.assertIn("Application sent", apply_res.get_data(as_text=True))

    def test_employer_register_post_edit_delete_job(self) -> None:
        reg_page = self.client.get("/register/employer")
        self.assertEqual(reg_page.status_code, 200)
        csrf = extract_csrf(reg_page.get_data(as_text=True))

        res = self.client.post(
            "/register/employer",
            data={
                "csrf_token": csrf,
                "full_name": "Kavita Rao",
                "mobile": "9880099999",
                "employer_type": "Homeowner / Individual",
                "company_name": "Rao Villa",
                "location": "HSR Layout, Bengaluru",
                "password": "secret123",
                "confirm_password": "secret123",
            },
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)
        self.assertIn("EMPLOYER ACCOUNT", html)

        csrf_dash = extract_csrf(html)
        post_res = self.client.post(
            "/jobs/create",
            data={
                "csrf_token": csrf_dash,
                "title": "Kitchen Sink & Tap Fixing",
                "skill_category": "Plumbing",
                "required_skills": ["Plumbing", "Helper & Loading"],
                "location": "HSR Layout, Bengaluru",
                "daily_wage": "900",
                "workers_needed": "1",
                "duration": "2 Days",
                "work_date": "Tomorrow",
                "shift_timing": "Full Day (9 AM - 6 PM)",
                "description": "Replace kitchen sink mixer tap and check drain pipe.",
            },
            follow_redirects=True,
        )
        self.assertEqual(post_res.status_code, 200)
        body = post_res.get_data(as_text=True)
        self.assertIn("Kitchen Sink &amp; Tap Fixing", body)
        self.assertIn("Plumbing, Helper &amp; Loading", body)

        # Find created job id from edit link
        match = re.search(r"/jobs/(\d+)/edit", body)
        self.assertIsNotNone(match)
        job_id = int(match.group(1))

        # Detail view & Edit
        detail_res = self.client.get(f"/jobs/{job_id}")
        self.assertEqual(detail_res.status_code, 200)
        self.assertIn("Kitchen Sink &amp; Tap Fixing", detail_res.get_data(as_text=True))

        edit_page = self.client.get(f"/jobs/{job_id}/edit")
        edit_csrf = extract_csrf(edit_page.get_data(as_text=True))
        edit_res = self.client.post(
            f"/jobs/{job_id}/edit",
            data={
                "csrf_token": edit_csrf,
                "title": "Kitchen Plumbing & Tap Upgrade",
                "skill_category": "Plumbing",
                "required_skills": ["Plumbing"],
                "location": "HSR Layout, Bengaluru",
                "daily_wage": "950",
                "workers_needed": "1",
                "duration": "2 Days",
                "work_date": "Tomorrow",
                "shift_timing": "Full Day (9 AM - 6 PM)",
                "description": "Updated scope: install brass mixer and check under-sink trap.",
            },
            follow_redirects=True,
        )
        self.assertIn("Kitchen Plumbing &amp; Tap Upgrade", edit_res.get_data(as_text=True))

        # Delete job
        del_csrf = extract_csrf(edit_res.get_data(as_text=True))
        del_res = self.client.post(
            f"/jobs/{job_id}/delete",
            data={"csrf_token": del_csrf},
            follow_redirects=True,
        )
        self.assertIn("Job posting deleted", del_res.get_data(as_text=True))

    def test_hire_and_daily_wage_payment_management_and_messages(self) -> None:
        # 1. Seeded Worker (9845011101) checks seeded payment ledger
        w_login = self.client.get("/login/worker")
        w_csrf = extract_csrf(w_login.get_data(as_text=True))
        self.client.post(
            "/login/worker",
            data={"csrf_token": w_csrf, "role": "WORKER", "mobile": "9845011101", "password": "Pass@123"},
            follow_redirects=True,
        )
        pay_res = self.client.get("/payments")
        self.assertEqual(pay_res.status_code, 200)
        pay_html = pay_res.get_data(as_text=True)
        self.assertIn("₹850/day", pay_html)
        self.assertIn("4 day(s)", pay_html)
        self.assertIn("₹3400", pay_html)
        self.assertIn("₹1700", pay_html)
        self.assertIn("PARTIAL", pay_html)

        # Logout worker
        self.client.post("/logout", data={"csrf_token": extract_csrf(pay_html)}, follow_redirects=True)

        # 2. Employer logs in, updates payment record to PAID, and sends coordination message
        e_login = self.client.get("/login/employer")
        e_csrf = extract_csrf(e_login.get_data(as_text=True))
        self.client.post(
            "/login/employer",
            data={"csrf_token": e_csrf, "role": "EMPLOYER", "mobile": "9880022201", "password": "Pass@123"},
            follow_redirects=True,
        )

        emp_pay = self.client.get("/payments")
        emp_pay_html = emp_pay.get_data(as_text=True)
        pay_match = re.search(r"/payments/(\d+)/update", emp_pay_html)
        self.assertIsNotNone(pay_match)
        payment_id = int(pay_match.group(1))

        upd_res = self.client.post(
            f"/payments/{payment_id}/update",
            data={
                "csrf_token": extract_csrf(emp_pay_html),
                "agreed_daily_wage": "900",
                "working_days": "4",
                "amount_received": "3600",
                "payment_mode": "UPI",
                "notes": "Final balance cleared",
            },
            follow_redirects=True,
        )
        upd_html = upd_res.get_data(as_text=True)
        self.assertIn("Payment record updated (PAID)", upd_html)
        self.assertIn("₹3600", upd_html)

        # Send coordination message on application #1
        msg_page = self.client.get("/applications/1/messages")
        self.assertEqual(msg_page.status_code, 200)
        msg_res = self.client.post(
            "/applications/1/messages",
            data={"csrf_token": extract_csrf(msg_page.get_data(as_text=True)), "body": "All dues settled, thank you!"},
            follow_redirects=True,
        )
        self.assertIn("All dues settled, thank you!", msg_res.get_data(as_text=True))

    def test_workers_directory_and_about(self) -> None:
        w_res = self.client.get("/workers?skill=Electrical")
        self.assertEqual(w_res.status_code, 200)
        self.assertIn("Manjunath K", w_res.get_data(as_text=True))

        about_res = self.client.get("/about")
        self.assertEqual(about_res.status_code, 200)
        self.assertIn("Zero Commission", about_res.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
