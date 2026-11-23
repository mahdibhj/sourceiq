"""Throttling as it behaves behind the BFF (docs/SECURITY_REVIEW.md).

Every unauthenticated call reaches the API from the frontend container. Keyed
on that address, the 5/min login limit was one bucket for the whole user base:
five wrong passwords from anyone locked everybody out of login, and 60
anonymous token refreshes a minute logged everyone out.
"""

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .tests import THROTTLE_CACHE


@override_settings(CACHES=THROTTLE_CACHE)
class ThrottlingBehindTheBffTests(APITestCase):
    def setUp(self):
        cache.clear()
        User.objects.create_user(username="grace", email="grace@example.com", password="supersecret123")
        User.objects.create_user(username="heidi", email="heidi@example.com", password="supersecret123")

    def login(self, username, password, client_ip):
        # What the BFF sends: Traefik's X-Forwarded-For, from the BFF's own address.
        return self.client.post(
            "/api/v1/auth/login/",
            {"username": username, "password": password},
            REMOTE_ADDR="172.18.0.5",
            HTTP_X_FORWARDED_FOR=client_ip,
        )

    def test_one_attackers_failures_do_not_lock_out_other_users(self):
        for _ in range(6):
            self.login("grace", "wrong", "203.0.113.7")
        self.assertEqual(self.login("grace", "wrong", "203.0.113.7").status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        # Another browser, same BFF container: unaffected.
        self.assertEqual(self.login("heidi", "supersecret123", "198.51.100.20").status_code, status.HTTP_200_OK)

    def test_the_last_forwarded_address_is_used_not_one_the_client_wrote(self):
        for _ in range(5):
            self.login("grace", "wrong", "1.1.1.1, 203.0.113.7")
        # A different spoofed first entry doesn't buy a fresh bucket.
        self.assertEqual(
            self.login("grace", "wrong", "9.9.9.9, 203.0.113.7").status_code, status.HTTP_429_TOO_MANY_REQUESTS
        )

    def test_rotating_addresses_does_not_lift_the_per_account_bound(self):
        statuses = [self.login("grace", "wrong", f"203.0.113.{i}").status_code for i in range(31)]
        self.assertEqual(statuses[:30], [status.HTTP_401_UNAUTHORIZED] * 30)
        self.assertEqual(statuses[30], status.HTTP_429_TOO_MANY_REQUESTS)

    def test_token_refresh_is_not_a_shared_bucket(self):
        for _ in range(70):
            response = self.client.post("/api/v1/auth/refresh/", {"refresh": "not-a-token"}, REMOTE_ADDR="172.18.0.5")
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class RegistrationPasswordPolicyTests(APITestCase):
    """AUTH_PASSWORD_VALIDATORS were configured but never ran on
    registration: `create_user` hashes whatever it gets."""

    def test_weak_passwords_are_refused(self):
        for password in ("12345678", "password", "weakuser1"):
            with self.subTest(password):
                response = self.client.post(
                    "/api/v1/auth/register/",
                    {"username": "weakuser1", "email": "weak@example.com", "password": password},
                )
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(User.objects.filter(username="weakuser1").exists())

    def test_a_reasonable_password_is_accepted(self):
        response = self.client.post(
            "/api/v1/auth/register/",
            {"username": "stronguser", "email": "strong@example.com", "password": "correct-horse-battery-9"},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
