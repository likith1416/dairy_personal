import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import database


os.environ.pop("APP_ENV", None)
TEST_DATABASE_DIR = tempfile.TemporaryDirectory()
database.DATABASE_PATH = Path(TEST_DATABASE_DIR.name) / "personal_diary.db"

import app as diary
from werkzeug.security import check_password_hash


class DiaryAuthAndAppTests(unittest.TestCase):
    def setUp(self):
        diary.app.config.update(TESTING=True, SECRET_KEY="test-secret")
        database.init_db()
        with database.get_connection() as connection:
            connection.execute("DELETE FROM diary_entries")
            connection.execute("DELETE FROM users")
        self.client = diary.app.test_client()

    def csrf_token(self, client=None, path="/login"):
        test_client = client or self.client
        response = test_client.get(path)
        self.assertEqual(response.status_code, 200)
        with test_client.session_transaction() as browser_session:
            return browser_session["csrf_token"]

    def signup(self, full_name="Alex Reader", email="alex@example.com", password="Lavender123"):
        token = self.csrf_token(self.client, "/signup")
        return self.client.post(
            "/signup",
            data={
                "csrf_token": token,
                "full_name": full_name,
                "email": email,
                "password": password,
                "confirm_password": password,
            },
        )

    def login(self, client, email, password, remember=False):
        token = self.csrf_token(client, "/login")
        data = {"csrf_token": token, "email": email, "password": password}
        if remember:
            data["remember"] = "on"
        return client.post("/login", data=data)

    def create_entry(self, client, title="Private note"):
        page = client.get("/add")
        self.assertEqual(page.status_code, 200)
        with client.session_transaction() as browser_session:
            token = browser_session["csrf_token"]
        return client.post(
            "/add",
            data={
                "csrf_token": token,
                "date": "2026-12-10",
                "title": title,
                "description": "A quiet moment by the water.",
            },
        )

    def test_signup_validation_duplicate_login_remember_and_logout(self):
        self.assertEqual(self.client.get("/login").status_code, 200)
        bad_signup = self.client.post(
            "/signup",
            data={
                "csrf_token": self.csrf_token(self.client, "/signup"),
                "full_name": "Alex",
                "email": "not-an-email",
                "password": "short",
                "confirm_password": "different",
            },
        )
        self.assertEqual(bad_signup.status_code, 400)
        self.assertIn(b"valid email address", bad_signup.data)
        self.assertIn(b"passwords do not match", bad_signup.data)

        created = self.signup()
        self.assertEqual(created.status_code, 302)
        self.assertEqual(created.headers["Location"], "/dashboard")
        self.assertEqual(self.client.get("/dashboard").status_code, 200)

        with database.get_connection() as connection:
            user = connection.execute(
                "SELECT id, full_name, email, password_hash FROM users"
            ).fetchone()
        self.assertEqual(user["email"], "alex@example.com")
        self.assertNotEqual(user["password_hash"], "Lavender123")
        self.assertTrue(check_password_hash(user["password_hash"], "Lavender123"))

        other_client = diary.app.test_client()
        duplicate = other_client.post(
            "/signup",
            data={
                "csrf_token": self.csrf_token(other_client, "/signup"),
                "full_name": "Alex Again",
                "email": "ALEX@example.com",
                "password": "AnotherPass123",
                "confirm_password": "AnotherPass123",
            },
        )
        self.assertEqual(duplicate.status_code, 400)
        self.assertIn(b"already exists", duplicate.data)

        self.assertEqual(self.client.get("/logout").status_code, 302)
        self.assertIn("/login", self.client.get("/").headers["Location"])
        self.assertEqual(self.client.get("/login").status_code, 200)
        bad_login = self.login(self.client, "alex@example.com", "wrong-password")
        self.assertEqual(bad_login.status_code, 401)
        self.assertIn(b"couldn&#39;t find an account", bad_login.data)
        good_login = self.login(self.client, "ALEX@example.com", "Lavender123", remember=True)
        self.assertEqual(good_login.status_code, 302)
        with self.client.session_transaction() as browser_session:
            self.assertTrue(browser_session.permanent)
            self.assertIn("user_id", browser_session)

    def test_private_routes_and_user_specific_crud(self):
        self.assertIn("/login", self.client.get("/").headers["Location"])
        self.assertEqual(self.client.get("/api/entries").status_code, 401)
        self.assertEqual(self.client.get("/entries").status_code, 302)

        self.assertEqual(self.signup().status_code, 302)
        first_user_id = self.client.get("/dashboard").status_code
        self.assertEqual(first_user_id, 200)
        self.assertEqual(self.create_entry(self.client, "First user's page").status_code, 302)
        with database.get_connection() as connection:
            first_entry = connection.execute(
                "SELECT id, user_id FROM diary_entries"
            ).fetchone()

        second_client = diary.app.test_client()
        second_token = self.csrf_token(second_client, "/signup")
        second_signup = second_client.post(
            "/signup",
            data={
                "csrf_token": second_token,
                "full_name": "Sam Writer",
                "email": "sam@example.com",
                "password": "SecondPass456",
                "confirm_password": "SecondPass456",
            },
        )
        self.assertEqual(second_signup.status_code, 302)
        self.assertEqual(second_client.get("/entries").status_code, 200)
        self.assertEqual(second_client.get("/api/entries").get_json(), [])
        self.assertEqual(second_client.get(f"/entry/{first_entry['id']}").status_code, 404)
        self.assertEqual(second_client.get(f"/edit/{first_entry['id']}").status_code, 404)
        with second_client.session_transaction() as browser_session:
            second_token = browser_session["csrf_token"]
        self.assertEqual(
            second_client.post(
                f"/delete/{first_entry['id']}",
                data={"csrf_token": second_token},
            ).status_code,
            404,
        )
        with database.get_connection() as connection:
            self.assertIsNotNone(
                connection.execute(
                    "SELECT id FROM diary_entries WHERE id = ?",
                    (first_entry["id"],),
                ).fetchone()
            )

        self.assertEqual(self.create_entry(second_client, "Second user's page").status_code, 302)
        with second_client.session_transaction() as browser_session:
            second_token = browser_session["csrf_token"]
        api_created = second_client.post(
            "/api/entries",
            headers={"X-CSRF-Token": second_token},
            json={
                "date": "2026-12-12",
                "title": "Second user's API page",
                "description": "JSON diary content.",
            },
        )
        self.assertEqual(api_created.status_code, 201)
        api_entry_id = api_created.get_json()["id"]
        self.assertNotIn("password_hash", api_created.get_json())
        self.assertEqual(
            self.client.get(f"/api/entries/{api_entry_id}").status_code,
            404,
        )
        with self.client.session_transaction() as browser_session:
            first_token = browser_session["csrf_token"]
        self.assertEqual(
            self.client.patch(
                f"/api/entries/{api_entry_id}",
                headers={"X-CSRF-Token": first_token},
                json={"title": "Unauthorized"},
            ).status_code,
            404,
        )
        self.assertEqual(len(second_client.get("/api/entries").get_json()), 2)
        self.assertEqual(len(self.client.get("/api/entries").get_json()), 1)
        self.assertNotIn(
            "user_id",
            self.client.get("/api/entries").get_json()[0],
        )

    def test_html_crud_search_calendar_and_csrf(self):
        self.signup()
        no_token = self.client.post(
            "/add",
            data={
                "date": "2026-12-10",
                "title": "Rejected",
                "description": "No CSRF token.",
            },
        )
        self.assertEqual(no_token.status_code, 400)
        self.assertEqual(self.create_entry(self.client, "A winter walk").status_code, 302)
        entry = self.client.get("/api/entries").get_json()[0]
        entry_id = entry["id"]
        self.assertNotIn("password_hash", entry)

        edit_page = self.client.get(f"/edit/{entry_id}")
        self.assertEqual(edit_page.status_code, 200)
        with self.client.session_transaction() as browser_session:
            token = browser_session["csrf_token"]
        edited = self.client.post(
            f"/edit/{entry_id}",
            data={
                "csrf_token": token,
                "date": "2026-12-11",
                "title": "A winter walk, revised",
                "description": "I noticed the first snow on the trail.",
            },
        )
        self.assertEqual(edited.status_code, 302)
        self.assertEqual(self.client.get("/search?q=first+snow").status_code, 200)
        self.assertEqual(self.client.get("/entries?month=2026-12").status_code, 200)
        calendar = self.client.get("/calendar?month=2026-12")
        self.assertEqual(calendar.status_code, 200)
        self.assertIn(b"December 2026", calendar.data)

        self.assertEqual(self.client.get(f"/entry/{entry_id}").status_code, 200)
        self.assertEqual(self.client.post(f"/delete/{entry_id}").status_code, 400)
        with self.client.session_transaction() as browser_session:
            token = browser_session["csrf_token"]
        deleted = self.client.post(
            f"/delete/{entry_id}", data={"csrf_token": token}
        )
        self.assertEqual(deleted.status_code, 302)
        self.assertEqual(self.client.get(f"/entry/{entry_id}").status_code, 404)

    def test_existing_database_migration_preserves_and_claims_entries(self):
        old_path = Path(TEST_DATABASE_DIR.name) / "legacy.db"
        with sqlite3.connect(old_path) as connection:
            connection.execute(
                """
                CREATE TABLE diary_entries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date DATE NOT NULL,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute(
                "INSERT INTO diary_entries (date, title, description) VALUES (?, ?, ?)",
                ("2024-06-01", "Legacy memory", "This record predates accounts."),
            )
            connection.commit()
        connection.close()

        previous_path = database.DATABASE_PATH
        try:
            database.DATABASE_PATH = old_path
            database.init_db()
            with database.get_connection() as connection:
                before_signup = connection.execute(
                    "SELECT id, title, user_id FROM diary_entries"
                ).fetchone()
            self.assertEqual(before_signup["title"], "Legacy memory")
            self.assertIsNone(before_signup["user_id"])

            client = diary.app.test_client()
            token = self.csrf_token(client, "/signup")
            response = client.post(
                "/signup",
                data={
                    "csrf_token": token,
                    "full_name": "Legacy Owner",
                    "email": "legacy@example.com",
                    "password": "LegacyPass123",
                    "confirm_password": "LegacyPass123",
                },
            )
            self.assertEqual(response.status_code, 302)
            with database.get_connection() as connection:
                after_signup = connection.execute(
                    "SELECT id, title, description, user_id FROM diary_entries"
                ).fetchone()
            self.assertEqual(after_signup["id"], before_signup["id"])
            self.assertEqual(after_signup["title"], "Legacy memory")
            self.assertEqual(after_signup["description"], "This record predates accounts.")
            self.assertEqual(after_signup["user_id"], 1)
            self.assertEqual(client.get("/entries").status_code, 200)
        finally:
            database.DATABASE_PATH = previous_path


if __name__ == "__main__":
    unittest.main()
