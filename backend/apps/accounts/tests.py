from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APITestCase


class AuthFlowTests(APITestCase):
    def test_register_creates_user_and_profile(self):
        response = self.client.post(
            "/api/v1/auth/register/",
            {"username": "alice", "email": "alice@example.com", "password": "supersecret123"},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(username="alice")
        self.assertTrue(user.check_password("supersecret123"))
        self.assertTrue(hasattr(user, "profile"))

    def test_login_refresh_logout_flow(self):
        User.objects.create_user(username="bob", email="bob@example.com", password="supersecret123")

        login = self.client.post("/api/v1/auth/login/", {"username": "bob", "password": "supersecret123"})
        self.assertEqual(login.status_code, status.HTTP_200_OK)
        access = login.data["access"]
        refresh = login.data["refresh"]

        refreshed = self.client.post("/api/v1/auth/refresh/", {"refresh": refresh})
        self.assertEqual(refreshed.status_code, status.HTTP_200_OK)
        rotated_refresh = refreshed.data["refresh"]

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        logout = self.client.post("/api/v1/auth/logout/", {"refresh": rotated_refresh})
        self.assertEqual(logout.status_code, status.HTTP_204_NO_CONTENT)

    def test_profile_me_requires_auth(self):
        response = self.client.get("/api/v1/accounts/profile/me/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_profile_me_get_and_update(self):
        User.objects.create_user(username="carol", email="carol@example.com", password="supersecret123")
        login = self.client.post("/api/v1/auth/login/", {"username": "carol", "password": "supersecret123"})
        access = login.data["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

        get_response = self.client.get("/api/v1/accounts/profile/me/")
        self.assertEqual(get_response.status_code, status.HTTP_200_OK)
        self.assertEqual(get_response.data["user"]["username"], "carol")

        patch_response = self.client.patch("/api/v1/accounts/profile/me/", {"job_title": "Data Engineer"})
        self.assertEqual(patch_response.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_response.data["job_title"], "Data Engineer")

    def test_profile_me_exposes_is_superuser(self):
        # Agents Studio's status pill only offers
        # "Legacy" to a superuser, so the frontend needs this flag from
        # somewhere; this is its one source.
        User.objects.create_user(username="dave", email="dave@example.com", password="supersecret123", is_superuser=True)
        login = self.client.post("/api/v1/auth/login/", {"username": "dave", "password": "supersecret123"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

        response = self.client.get("/api/v1/accounts/profile/me/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["user"]["is_superuser"])

    def test_profile_me_is_superuser_false_by_default(self):
        User.objects.create_user(username="erin", email="erin@example.com", password="supersecret123")
        login = self.client.post("/api/v1/auth/login/", {"username": "erin", "password": "supersecret123"})
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")

        response = self.client.get("/api/v1/accounts/profile/me/")
        self.assertFalse(response.data["user"]["is_superuser"])


# The suite runs with a dummy cache so throttling can't accumulate across
# tests (config/test_runner.py). These are the tests that put a real cache
# back — a local, per-test one, cleared in setUp so each starts from an empty
# history — and they are therefore the only place the rate limits of
# docs/SECURITY_REVIEW.md S-14 are actually exercised (see also test_security.py).
THROTTLE_CACHE = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "throttle-tests",
    }
}


@override_settings(CACHES=THROTTLE_CACHE)
class LoginThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()
        User.objects.create_user(username="frank", email="frank@example.com", password="supersecret123")

    def test_sixth_login_attempt_in_a_minute_is_throttled(self):
        # Five is the configured `login` rate. The attempts are deliberately
        # wrong: bruteforce is what this bounds, and a failed attempt must
        # count as much as a successful one or the limit means nothing.
        for _ in range(5):
            response = self.client.post("/api/v1/auth/login/", {"username": "frank", "password": "wrong"})
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

        throttled = self.client.post("/api/v1/auth/login/", {"username": "frank", "password": "wrong"})
        self.assertEqual(throttled.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_correct_credentials_are_throttled_too_once_the_limit_is_reached(self):
        # An attacker who guesses right on the sixth try gains nothing: the
        # throttle runs before authentication, not after it.
        for _ in range(5):
            self.client.post("/api/v1/auth/login/", {"username": "frank", "password": "wrong"})

        throttled = self.client.post("/api/v1/auth/login/", {"username": "frank", "password": "supersecret123"})
        self.assertEqual(throttled.status_code, status.HTTP_429_TOO_MANY_REQUESTS)


@override_settings(CACHES=THROTTLE_CACHE)
class RegisterThrottleTests(APITestCase):
    def setUp(self):
        cache.clear()

    def test_mass_account_creation_is_bounded(self):
        for i in range(10):
            response = self.client.post(
                "/api/v1/auth/register/",
                {"username": f"mass{i}", "email": f"mass{i}@example.com", "password": "supersecret123"},
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        throttled = self.client.post(
            "/api/v1/auth/register/",
            {"username": "mass10", "email": "mass10@example.com", "password": "supersecret123"},
        )
        self.assertEqual(throttled.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertFalse(User.objects.filter(username="mass10").exists())


class ThrottleRateDefaultsTests(SimpleTestCase):
    """The API_THROTTLE_* overrides exist for automated test stacks only; a
    deployment that sets none of them must get the production rates."""

    def test_defaults_are_the_production_rates(self):
        import os

        from django.conf import settings

        overridden = [name for name in os.environ if name.startswith("API_THROTTLE_")]
        if overridden:
            self.skipTest(f"rates overridden by the environment: {overridden}")
        self.assertEqual(
            settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"],
            {
                "anon": "60/min",
                "user": "2000/hour",
                "login": "5/min",
                "login_account": "30/hour",
                "register": "10/hour",
                "connection_test": "10/min",
            },
        )
