import hashlib
import hmac
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

from app import create_app, create_manager, database_connection, password_hash


class ResidenceApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        database = Path(self.temporary_directory.name) / "test.sqlite3"
        self.app = create_app({"TESTING": True, "DATABASE": str(database), "DATA_CIPHER": Fernet(Fernet.generate_key()), "MANAGER_EMAILS": {"new-manager@example.test"}})
        self.client = self.app.test_client()
        with self.app.app_context():
            with database_connection(database) as connection:
                cipher = self.app.config["DATA_CIPHER"]
                connection.execute(
                    "INSERT INTO users (email_lookup, email_encrypted, name_encrypted, password_hash, role, created_at) "
                    "VALUES (?, ?, ?, ?, 'manager', '2026-01-01T00:00:00+00:00')",
                    (
                        hmac.new(cipher._signing_key, b"manager@example.test", hashlib.sha256).hexdigest(),
                        cipher.encrypt(b"manager@example.test").decode(),
                        cipher.encrypt(b"Manager User").decode(),
                        password_hash("secure-manager-password"),
                    ),
                )
                connection.commit()

    def tearDown(self):
        self.temporary_directory.cleanup()

    def signup_applicant(self):
        return self.client.post("/api/auth/signup", json={"name": "A Student", "email": "student@example.test", "password": "secure-applicant-password"})

    def test_application_is_private_and_manager_can_update_it(self):
        self.assertEqual(self.signup_applicant().status_code, 201)
        application_data = {
            "name": "A Student",
            "studentNumber": "UMP-12345",
            "phone": "+27821234567",
            "course": "BSc Agriculture",
            "studyYear": "1st year",
            "nsfas": "Approved",
            "intakeYear": 2027,
            "consent": True,
        }
        created = self.client.post("/api/applications", json=application_data)
        self.assertEqual(created.status_code, 201)
        reference = created.json["application"]["reference"]
        with database_connection(self.app.config["DATABASE"]) as connection:
            user_row = connection.execute("SELECT email_encrypted, name_encrypted, password_hash FROM users WHERE role = 'applicant'").fetchone()
            application_row = connection.execute("SELECT payload_encrypted FROM applications WHERE reference = ?", (reference,)).fetchone()
        self.assertNotIn("student@example.test", user_row["email_encrypted"])
        self.assertNotIn("A Student", user_row["name_encrypted"])
        self.assertNotIn("secure-applicant-password", user_row["password_hash"])
        self.assertNotIn("UMP-12345", application_row["payload_encrypted"])
        self.client.post("/api/auth/logout", json={})
        self.assertEqual(self.client.get("/api/applications").status_code, 401)

        manager_login = self.client.post("/api/auth/login", json={"email": "manager@example.test", "password": "secure-manager-password"})
        self.assertEqual(manager_login.status_code, 200, manager_login.json)
        manager_list = self.client.get("/api/applications").json["applications"]
        self.assertEqual(len(manager_list), 1)
        self.assertEqual(manager_list[0]["studentNumber"], "UMP-12345")
        update = self.client.patch(f"/api/applications/{reference}", json={"status": "Under review", "feedback": "Please check your email."})
        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.json["emailStatus"], "not_configured")
        self.client.post("/api/auth/logout", json={})

        self.client.post("/api/auth/login", json={"email": "student@example.test", "password": "secure-applicant-password"})
        applicant_view = self.client.get("/api/applications").json["applications"]
        self.assertEqual(applicant_view[0]["status"], "Under review")
        self.assertEqual(applicant_view[0]["feedback"], "Please check your email.")

    def test_manager_signup_needs_allowlisted_email_but_no_registration_code(self):
        payload = {"name": "New Manager", "email": "new-manager@example.test", "password": "secure-manager-password", "role": "manager"}
        response = self.client.post("/api/auth/signup", json=payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["user"]["role"], "manager")
        self.assertEqual(self.client.get("/api/intakes").status_code, 200)
        self.client.post("/api/auth/logout", json={})
        login = self.client.post("/api/auth/login", json={"email": payload["email"], "password": payload["password"]})
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.json["user"]["role"], "manager")

    def test_non_allowlisted_manager_signup_is_rejected(self):
        payload = {"name": "Unapproved Manager", "email": "outside@example.test", "password": "secure-manager-password", "role": "manager"}
        response = self.client.post("/api/auth/signup", json=payload)
        self.assertEqual(response.status_code, 403)

    def test_manager_can_delete_application_but_applicant_cannot(self):
        self.signup_applicant()
        payload = {"name": "A Student", "studentNumber": "UMP-DEL-1", "phone": "0821234567", "course": "BSc", "studyYear": "1st year", "nsfas": "Approved", "intakeYear": 2027, "consent": True}
        created = self.client.post("/api/applications", json=payload)
        reference = created.json["application"]["reference"]
        denied = self.client.delete(f"/api/applications/{reference}")
        self.assertEqual(denied.status_code, 403)
        self.client.post("/api/auth/logout", json={})
        self.client.post("/api/auth/login", json={"email": "manager@example.test", "password": "secure-manager-password"})
        deleted = self.client.delete(f"/api/applications/{reference}")
        self.assertEqual(deleted.status_code, 200)
        self.assertEqual(self.client.get("/api/applications").json["applications"], [])
        self.assertEqual(self.client.delete(f"/api/applications/{reference}").status_code, 404)

    def test_manager_feedback_sends_email_when_smtp_is_configured(self):
        self.signup_applicant()
        payload = {"name": "A Student", "studentNumber": "UMP-MAIL-1", "phone": "0821234567", "course": "BSc", "studyYear": "1st year", "nsfas": "Approved", "intakeYear": 2027, "consent": True}
        reference = self.client.post("/api/applications", json=payload).json["application"]["reference"]
        self.client.post("/api/auth/logout", json={})
        self.client.post("/api/auth/login", json={"email": "manager@example.test", "password": "secure-manager-password"})
        self.app.config.update(SMTP_HOST="smtp.example.test", SMTP_PORT=587, SMTP_SENDER="residence@example.test", SMTP_STARTTLS=True, SMTP_USERNAME="", SMTP_PASSWORD="", SMTP_USE_SSL=False)
        with patch("app.smtplib.SMTP") as smtp_class:
            smtp = smtp_class.return_value.__enter__.return_value
            update = self.client.patch(f"/api/applications/{reference}", json={"status": "Waiting list", "feedback": "We will contact you soon."})
        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.json["emailStatus"], "sent")
        self.assertEqual(smtp.send_message.call_args.args[0]["To"], "student@example.test")

    def test_application_uses_requested_status_labels(self):
        self.signup_applicant()
        payload = {"name": "A Student", "studentNumber": "UMP-STATUS-1", "phone": "0821234567", "course": "BSc", "studyYear": "1st year", "nsfas": "Approved", "intakeYear": 2027, "consent": True}
        reference = self.client.post("/api/applications", json=payload).json["application"]["reference"]
        self.client.post("/api/auth/logout", json={})
        self.client.post("/api/auth/login", json={"email": "manager@example.test", "password": "secure-manager-password"})
        self.client.patch(f"/api/applications/{reference}", json={"status": "Application approved", "feedback": "Welcome."})
        self.client.post("/api/auth/logout", json={})
        self.client.post("/api/auth/login", json={"email": "student@example.test", "password": "secure-applicant-password"})
        self.assertEqual(self.client.get("/api/applications").json["applications"][0]["status"], "Application approved")

    def test_manager_can_control_intake_and_capacity_closes_year(self):
        self.client.post("/api/auth/login", json={"email": "manager@example.test", "password": "secure-manager-password"})
        settings_response = self.client.put("/api/intakes/2027", json={"isOpen": True, "capacity": 1, "notice": "The 2027 residence places are full. Contact the manager."})
        self.assertEqual(settings_response.status_code, 200)
        self.assertTrue(settings_response.json["intake"]["isOpen"])
        self.client.post("/api/auth/logout", json={})

        self.signup_applicant()
        payload = {"name": "A Student", "studentNumber": "UMP-2027-1", "phone": "0821234567", "course": "BSc", "studyYear": "1st year", "nsfas": "Approved", "intakeYear": 2027, "consent": True}
        accepted = self.client.post("/api/applications", json=payload)
        self.assertEqual(accepted.status_code, 201)
        self.assertTrue(accepted.json["application"]["reference"].startswith("JB27-"))
        self.client.post("/api/auth/logout", json={})

        self.client.post("/api/auth/signup", json={"name": "Second Student", "email": "second@example.test", "password": "secure-applicant-password"})
        rejected = self.client.post("/api/applications", json={**payload, "name": "Second Student", "studentNumber": "UMP-2027-2"})
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(rejected.json["reason"], "capacity_reached")
        self.assertEqual(rejected.json["error"], "The 2027 residence places are full. Contact the manager.")

    def test_closed_intake_returns_manager_notice_for_that_year(self):
        self.client.post("/api/auth/login", json={"email": "manager@example.test", "password": "secure-manager-password"})
        updated = self.client.put("/api/intakes/2028", json={"isOpen": False, "capacity": 50, "notice": "The 2028 intake is not open yet. Check back later."})
        self.assertEqual(updated.status_code, 200)
        self.client.post("/api/auth/logout", json={})
        self.signup_applicant()
        payload = {"name": "A Student", "studentNumber": "UMP-2028-1", "phone": "0821234567", "course": "BSc", "studyYear": "1st year", "nsfas": "Approved", "intakeYear": 2028, "consent": True}
        rejected = self.client.post("/api/applications", json=payload)
        self.assertEqual(rejected.status_code, 409)
        self.assertEqual(rejected.json["reason"], "intake_closed")
        self.assertEqual(rejected.json["error"], "The 2028 intake is not open yet. Check back later.")

    def test_applicant_cannot_change_intake_settings(self):
        self.signup_applicant()
        response = self.client.put("/api/intakes/2027", json={"isOpen": False, "capacity": 10, "notice": "Closed"})
        self.assertEqual(response.status_code, 403)

    def test_manager_is_created_only_by_private_provisioning(self):
        with patch("builtins.input", return_value="Provisioned Manager"), patch("app.getpass", side_effect=["secure-provisioned-password", "secure-provisioned-password"]):
            create_manager(self.app, "provisioned@example.test")
        response = self.client.post("/api/auth/login", json={"email": "provisioned@example.test", "password": "secure-provisioned-password"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["user"]["role"], "manager")

    def test_duplicate_student_number_is_rejected(self):
        self.signup_applicant()
        payload = {"name": "A Student", "studentNumber": "UMP-12345", "phone": "0821234567", "course": "BSc", "studyYear": "1st year", "nsfas": "Approved", "intakeYear": 2027, "consent": True}
        self.assertEqual(self.client.post("/api/applications", json=payload).status_code, 201)
        self.client.post("/api/auth/logout", json={})
        self.client.post("/api/auth/signup", json={"name": "Another Student", "email": "another@example.test", "password": "secure-applicant-password"})
        response = self.client.post("/api/applications", json={**payload, "name": "Another Student"})
        self.assertEqual(response.status_code, 409)

    def test_foreign_origin_is_rejected(self):
        response = self.client.post("/api/auth/signup", json={"name": "A Student", "email": "student@example.test", "password": "secure-applicant-password"}, headers={"Origin": "https://attacker.example"})
        self.assertEqual(response.status_code, 403)

    def test_residence_video_supports_browser_range_requests(self):
        response = self.client.get("/resvideo.mp4", headers={"Range": "bytes=0-31"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.mimetype, "video/mp4")
        self.assertEqual(len(response.data), 32)
        self.assertTrue(response.headers["Content-Range"].startswith("bytes 0-31/"))
        response.close()


if __name__ == "__main__":
    unittest.main()