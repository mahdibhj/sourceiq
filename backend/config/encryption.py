from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import models


def _fernet():
    return Fernet(settings.FERNET_KEY)


class EncryptedTextField(models.TextField):
    """Transparently encrypts values at rest using Fernet (settings.FERNET_KEY).

    Used for every stored secret in the project — DataSource.password_encrypted,
    TargetEnvironment.credentials_encrypted, LLMProviderConfig.api_key_encrypted — so
    they all share one encryption mechanism per BACKEND_ARCHITECTURE.md.
    """

    def get_prep_value(self, value):
        if not value:
            return value
        return _fernet().encrypt(value.encode()).decode()

    def from_db_value(self, value, expression, connection):
        if not value:
            return value
        try:
            return _fernet().decrypt(value.encode()).decode()
        except InvalidToken:
            return value
