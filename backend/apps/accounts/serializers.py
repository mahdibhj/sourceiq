from django.contrib.auth.models import User
from rest_framework import serializers

from .models import Profile


class UserSummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        # is_superuser — consumed by the frontend: Agents Studio's status
        # pill only offers
        # "Legacy" (agents_studio.models.WorkflowDefinition.Status.LEGACY) to
        # a superuser, mirroring the same gate WorkflowDefinitionSerializer
        # .validate_status enforces server-side. Read-only here, same as
        # every other field on this serializer — Django's built-in
        # is_superuser is never writable through the API.
        fields = ("id", "username", "email", "first_name", "last_name", "is_superuser")
        read_only_fields = fields


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = ("id", "username", "email", "password", "first_name", "last_name")

    def validate(self, attrs):
        # `create_user` hashes whatever it is given: AUTH_PASSWORD_VALIDATORS
        # (common passwords, all-numeric, too similar to the username) only
        # apply when called explicitly.
        from django.contrib.auth.password_validation import validate_password
        from django.core.exceptions import ValidationError as DjangoValidationError

        candidate = User(username=attrs.get("username", ""), email=attrs.get("email", ""))
        try:
            validate_password(attrs.get("password", ""), user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)}) from exc
        return attrs

    def create(self, validated_data):
        return User.objects.create_user(
            username=validated_data["username"],
            email=validated_data.get("email", ""),
            password=validated_data["password"],
            first_name=validated_data.get("first_name", ""),
            last_name=validated_data.get("last_name", ""),
        )


class ProfileSerializer(serializers.ModelSerializer):
    user = UserSummarySerializer(read_only=True)

    class Meta:
        model = Profile
        fields = ("user", "avatar", "phone", "job_title", "preferences", "created_at", "updated_at")
        read_only_fields = ("created_at", "updated_at")
