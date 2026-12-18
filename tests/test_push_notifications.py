import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ["GEMINI_API_KEY"] = "test-key"
os.environ.pop("FIREBASE_SERVICE_ACCOUNT_PATH", None)
os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)

import firebase_admin
from firebase_admin import credentials, firestore
from google import genai


class FakeSnapshot:
    def __init__(self, data):
        self.data = data
        self.exists = data is not None

    def to_dict(self):
        return self.data


class FakeDocument:
    def __init__(self, database, collection, document_id):
        self.database = database
        self.collection = collection
        self.document_id = document_id

    def set(self, data, merge=False):
        collection = self.database.data.setdefault(self.collection, {})
        if merge:
            collection.setdefault(self.document_id, {}).update(data)
        else:
            collection[self.document_id] = data

    def get(self):
        data = self.database.data.get(self.collection, {}).get(
            self.document_id
        )
        return FakeSnapshot(data)


class FakeCollection:
    def __init__(self, database, name):
        self.database = database
        self.name = name

    def document(self, document_id):
        return FakeDocument(self.database, self.name, document_id)


class FakeDatabase:
    def __init__(self):
        self.data = {}
        self.recursive_delete_error = None

    def collection(self, name):
        return FakeCollection(self, name)

    def recursive_delete(self, document):
        if self.recursive_delete_error:
            raise self.recursive_delete_error
        self.data.get(document.collection, {}).pop(document.document_id, None)


class FakeGenAIClient:
    def __init__(self, *args, **kwargs):
        self.models = self

    def generate_content(self, *args, **kwargs):
        return SimpleNamespace(text="test response")


with (
    patch.object(firebase_admin, "initialize_app"),
    patch.object(firestore, "client", return_value=FakeDatabase()),
    patch.object(credentials, "Certificate", return_value=object()),
    patch.object(credentials, "ApplicationDefault", return_value=object()),
    patch.object(genai, "Client", FakeGenAIClient),
):
    import main


class PushNotificationTests(unittest.TestCase):
    def setUp(self):
        self.database = FakeDatabase()
        main.db = self.database
        from fastapi.testclient import TestClient

        self.client = TestClient(main.app)

    def request_as_user(self, method, path, **kwargs):
        with patch.object(
            main.auth, "verify_id_token", return_value={"uid": "verified-user"}
        ):
            request = getattr(self.client, method)
            return request(
                path,
                headers={"Authorization": "Bearer valid-token"},
                **kwargs
            )

    def test_authenticated_registration_uses_verified_uid(self):
        response = self.request_as_user(
            "post",
            "/api/v1/notifications/device-token",
            json={
                "fcmToken": "device-token",
                "uid": "untrusted-user"
            }
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.database.data["users"]["verified-user"]["fcmToken"],
            "device-token"
        )
        self.assertNotIn("untrusted-user", self.database.data["users"])

    def test_registration_rejects_unauthenticated_request(self):
        response = self.client.post(
            "/api/v1/notifications/device-token",
            json={"fcmToken": "device-token"}
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.database.data, {})

    def test_registering_refreshed_token_replaces_previous_token(self):
        for token in ("old-token", "refreshed-token"):
            response = self.request_as_user(
                "post",
                "/api/v1/notifications/device-token",
                json={"fcmToken": token}
            )
            self.assertEqual(response.status_code, 200)

        user_data = self.database.data["users"]["verified-user"]
        self.assertEqual(user_data["fcmToken"], "refreshed-token")
        self.assertIn("fcmTokenUpdatedAt", user_data)

    def test_only_workout_updates_send_push_notifications(self):
        self.database.data["users"] = {
            "verified-user": {"fcmToken": "registered-token"}
        }

        with patch.object(
            main, "add_daily_data", return_value={"updated": True}
        ):
            with patch.object(
                main.messaging, "send", return_value="message-id"
            ) as send:
                workout_response = self.request_as_user(
                    "patch",
                    "/api/v1/workouts",
                    json={"date": "2026-12-16", "durationMinutes": 30}
                )
                self.request_as_user(
                    "patch",
                    "/api/v1/nutrition",
                    json={
                        "date": "2026-12-16",
                        "calories": 100,
                        "proteinGrams": 10,
                        "carbsGrams": 10,
                        "fatGrams": 2
                    }
                )
                self.request_as_user(
                    "patch",
                    "/api/v1/water",
                    json={"date": "2026-12-16", "amountMl": 250}
                )
                self.request_as_user(
                    "patch",
                    "/api/v1/steps",
                    json={"date": "2026-12-16", "count": 100}
                )

        self.assertEqual(workout_response.status_code, 200)
        self.assertEqual(workout_response.json()["pushNotification"], "sent")
        send.assert_called_once()
        message = send.call_args.args[0]
        self.assertEqual(message.token, "registered-token")
        self.assertEqual(message.notification.title, "Workout logged")
        self.assertIsNone(message.data)
        self.assertEqual(
            message.apns.payload.aps.sound,
            "default"
        )


class AccountDeletionTests(unittest.TestCase):
    def setUp(self):
        self.database = FakeDatabase()
        main.db = self.database
        from fastapi.testclient import TestClient

        self.client = TestClient(main.app)

    def request_as_user(self, **kwargs):
        with patch.object(
            main.auth, "verify_id_token", return_value={"uid": "verified-user"}
        ):
            return self.client.request(
                "DELETE",
                "/api/v1/account",
                headers={"Authorization": "Bearer valid-token"},
                **kwargs
            )

    def test_account_deletion_requires_authentication(self):
        response = self.client.delete("/api/v1/account")

        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.database.data, {})

    def test_deletion_uses_verified_uid_and_preserves_other_users(self):
        self.database.data["users"] = {
            "verified-user": {
                "profile": {"displayName": "Test"},
                "dailyLogs": {"2026-12-18": {"calories": 100}}
            },
            "other-user": {
                "profile": {"displayName": "Do not delete"},
                "dailyLogs": {"2026-12-18": {"calories": 200}}
            }
        }

        with patch.object(main.auth, "delete_user") as delete_user:
            response = self.request_as_user(json={"uid": "other-user"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"message": "Account deleted successfully"}
        )
        self.assertNotIn("verified-user", self.database.data["users"])
        self.assertEqual(
            self.database.data["users"]["other-user"]["dailyLogs"],
            {"2026-12-18": {"calories": 200}}
        )
        delete_user.assert_called_once_with("verified-user")

    def test_firestore_deletion_failure_does_not_delete_auth_account(self):
        self.database.recursive_delete_error = RuntimeError("Firestore failed")

        with patch.object(main.auth, "delete_user") as delete_user:
            response = self.request_as_user()

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()["detail"], "Failed to delete account data")
        delete_user.assert_not_called()

    def test_auth_deletion_failure_reports_partial_deletion(self):
        with patch.object(
            main.auth,
            "delete_user",
            side_effect=RuntimeError("Auth failed")
        ):
            response = self.request_as_user()

        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            response.json()["detail"],
            "Account data was deleted, but Firebase Auth account deletion failed"
        )


if __name__ == "__main__":
    unittest.main()
