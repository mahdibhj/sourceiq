"""Tests for the project-level configuration helpers in `config/`."""

from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config.settings.validation import validate_fernet_key, validate_secret_key


class ValidateSecretKeyTests(SimpleTestCase):
    def test_accepts_a_real_key(self):
        key = "k" * 50
        self.assertEqual(validate_secret_key(key), key)

    def test_rejects_the_env_example_placeholder(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_secret_key("your-secret-key-here")

    def test_rejects_the_django_insecure_prefix(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_secret_key("django-insecure-anything-at-all-that-is-long-enough")

    def test_rejects_an_empty_key(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_secret_key("")

    def test_rejects_a_truncated_key(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_secret_key("short")

    def test_message_never_contains_the_value(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            validate_secret_key("django-insecure-hunter2-do-not-log-this-value")
        self.assertNotIn("hunter2", str(ctx.exception))


class ValidateFernetKeyTests(SimpleTestCase):
    def test_accepts_a_generated_key(self):
        key = Fernet.generate_key().decode()
        self.assertEqual(validate_fernet_key(key), key)

    def test_rejects_the_env_example_placeholder(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_fernet_key("change-me-generate-a-real-fernet-key")

    def test_rejects_an_empty_key(self):
        with self.assertRaises(ImproperlyConfigured):
            validate_fernet_key("")

    def test_rejects_a_truncated_key(self):
        # The failure this catches in practice: a key that lost characters in a
        # copy-paste still looks right, and only fails at the first decryption.
        with self.assertRaises(ImproperlyConfigured):
            validate_fernet_key(Fernet.generate_key().decode()[:-5])


class ValidateServiceUrlsTests(SimpleTestCase):
    def test_rejects_the_example_password_and_names_the_setting_only(self):
        from config.settings.validation import validate_service_urls

        url = "redis://:change-me-generate-a-real-password@redis:6379/0"
        with self.assertRaises(ImproperlyConfigured) as ctx:
            validate_service_urls({"CELERY_BROKER_URL": url, "CACHE_URL": "redis://:real@redis:6379/3"})
        self.assertIn("CELERY_BROKER_URL", str(ctx.exception))
        self.assertNotIn("CACHE_URL", str(ctx.exception))
        self.assertNotIn("redis://", str(ctx.exception))

    def test_accepts_real_passwords(self):
        from config.settings.validation import validate_service_urls

        validate_service_urls({"DATABASE_URL": "postgres://u:s3cr3t@db:5432/x", "CACHE_URL": ""})


class ValidateThrottleRatesTests(SimpleTestCase):
    def test_shipped_defaults_pass(self):
        from config.settings.base import REST_FRAMEWORK
        from config.settings.validation import validate_throttle_rates

        validate_throttle_rates(
            {
                "anon": "60/min",
                "user": "2000/hour",
                "login": "5/min",
                "login_account": "30/hour",
                "register": "10/hour",
                "connection_test": "10/min",
            }
        )
        self.assertEqual(REST_FRAMEWORK["NUM_PROXIES"], 1)

    def test_e2e_rates_are_refused_in_production(self):
        from config.settings.validation import validate_throttle_rates

        for scope in ("login", "login_account", "register", "anon", "connection_test"):
            with self.subTest(scope), self.assertRaises(ImproperlyConfigured):
                validate_throttle_rates({scope: "100000/min"})

    def test_malformed_and_empty_rates_are_refused(self):
        from config.settings.validation import validate_throttle_rates

        for rate in ("", "fast", "10/week", "-1/min"):
            with self.subTest(rate), self.assertRaises(ImproperlyConfigured):
                validate_throttle_rates({"user": rate})


class WebSocketOriginTests(SimpleTestCase):
    def test_the_websocket_branch_checks_the_origin(self):
        from channels.security.websocket import OriginValidator

        from config.asgi import application

        self.assertIsInstance(application.application_mapping["websocket"], OriginValidator)
