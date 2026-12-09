import base64
import binascii
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from .audit import record_mini_admin_event
from .models import AdminMFADevice, AdminMFARecoveryCode
from .permissions import can_manage_target, is_mini_admin_manager

User = get_user_model()
PENDING_MFA_SESSION_KEY = "sdix_admin_mfa_pending"
MFA_SESSION_VERSION_KEY = "_sdix_admin_mfa_credential_version"
ADMIN_MFA_SURFACES = frozenset({"mini_admin", "django_admin"})
MFA_RESET_REASONS = frozenset(
    {"lost_device", "suspected_compromise", "user_request", "other"}
)
TOTP_PERIOD_SECONDS = 30
TOTP_DIGITS = 6
TOTP_VALID_WINDOW = 1
AES_GCM_NONCE_BYTES = 12
AES_GCM_TAG_BYTES = 16
MFA_KEY_AAD_PREFIX = b"sdix:admin-mfa:totp:v1:"


class MFAConfigurationError(RuntimeError):
    pass


def begin_pre_auth_challenge(request, user, surface):
    if surface not in ADMIN_MFA_SURFACES:
        raise ValidationError("Unsupported administrative authentication surface.")
    if not getattr(user, "is_active", False):
        raise PermissionDenied("An active administrative account is required.")

    session = request.session
    if hasattr(session, "flush"):
        session.flush()
    else:
        session.clear()
    expires_at = int(
        timezone.now().timestamp() + settings.MINI_ADMIN_MFA_CHALLENGE_SECONDS
    )
    session[PENDING_MFA_SESSION_KEY] = {
        "user_id": str(user.pk),
        "surface": surface,
        "expires_at": expires_at,
    }
    return expires_at


def get_pre_auth_challenge(request, surface):
    state = request.session.get(PENDING_MFA_SESSION_KEY)
    if (
        not isinstance(state, dict)
        or set(state) != {"user_id", "surface", "expires_at"}
        or state.get("surface") != surface
        or surface not in ADMIN_MFA_SURFACES
        or not isinstance(state.get("expires_at"), int)
        or state["expires_at"] <= int(timezone.now().timestamp())
    ):
        clear_pre_auth_challenge(request)
        return None

    user = User.objects.filter(pk=state["user_id"], is_active=True).first()
    if user is None:
        clear_pre_auth_challenge(request)
    return user


def clear_pre_auth_challenge(request):
    request.session.pop(PENDING_MFA_SESSION_KEY, None)


def _encryption_key():
    value = settings.MINI_ADMIN_MFA_ENCRYPTION_KEY
    if not value:
        raise MFAConfigurationError("The administrative MFA key is not configured.")
    try:
        encoded = value.encode("ascii")
        padding = b"=" * (-len(encoded) % 4)
        key = base64.b64decode(encoded + padding, altchars=b"-_", validate=True)
    except (UnicodeEncodeError, ValueError, binascii.Error) as exc:
        raise MFAConfigurationError("The administrative MFA key is invalid.") from exc
    if len(key) != 32:
        raise MFAConfigurationError("The administrative MFA key must decode to 32 bytes.")
    return key


def _aad(user_id):
    return MFA_KEY_AAD_PREFIX + str(user_id).encode("utf-8")


def _encrypt_secret(user_id, secret):
    nonce = secrets.token_bytes(AES_GCM_NONCE_BYTES)
    encrypted = AESGCM(_encryption_key()).encrypt(
        nonce,
        secret.encode("ascii"),
        _aad(user_id),
    )
    return nonce + encrypted


def _decrypt_secret(device):
    value = bytes(device.encrypted_secret or b"")
    if len(value) < AES_GCM_NONCE_BYTES + AES_GCM_TAG_BYTES:
        raise MFAConfigurationError("The stored administrative MFA credential is invalid.")
    nonce = value[:AES_GCM_NONCE_BYTES]
    encrypted = value[AES_GCM_NONCE_BYTES:]
    try:
        secret = AESGCM(_encryption_key()).decrypt(
            nonce,
            encrypted,
            _aad(device.user_id),
        ).decode("ascii")
        secret_bytes = base64.b32decode(secret, casefold=True)
    except (InvalidTag, UnicodeDecodeError, ValueError, binascii.Error) as exc:
        raise MFAConfigurationError("The stored administrative MFA credential is invalid.") from exc
    if len(secret_bytes) != 20:
        raise MFAConfigurationError("The stored administrative MFA credential is invalid.")
    return secret


def _totp_code_for_counter(secret, counter):
    key = base64.b32decode(secret, casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10**TOTP_DIGITS)).zfill(TOTP_DIGITS)


def totp_code(secret, at_time=None):
    timestamp = time.time() if at_time is None else at_time
    return _totp_code_for_counter(secret, int(timestamp // TOTP_PERIOD_SECONDS))


def _matching_timestep(secret, code, *, at_time=None):
    if not isinstance(code, str) or len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    timestamp = time.time() if at_time is None else at_time
    current = int(timestamp // TOTP_PERIOD_SECONDS)
    matches = [
        counter
        for counter in range(
            max(0, current - TOTP_VALID_WINDOW),
            current + TOTP_VALID_WINDOW + 1,
        )
        if hmac.compare_digest(_totp_code_for_counter(secret, counter), code)
    ]
    return max(matches) if matches else None


def _audit(
    event_type,
    *,
    user,
    actor=None,
    request=None,
    reason="",
    outcome="allowed",
):
    return record_mini_admin_event(
        event_type=event_type,
        actor=actor or user,
        target=user,
        target_type="user",
        request=request,
        metadata={"reason": reason, "outcome": outcome},
    )


def _provisioning_uri(user, secret):
    label = quote(user.email or user.get_username(), safe="")
    issuer = quote("SDIX Admin", safe="")
    return (
        f"otpauth://totp/{issuer}:{label}?secret={secret}"
        f"&issuer={issuer}&algorithm=SHA1&digits={TOTP_DIGITS}"
        f"&period={TOTP_PERIOD_SECONDS}"
    )


@transaction.atomic
def begin_enrollment(user, *, request=None):
    if not getattr(user, "is_active", False):
        raise PermissionDenied("An active administrative account is required.")

    secret = base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")
    encrypted_secret = _encrypt_secret(user.pk, secret)
    device = AdminMFADevice.objects.select_for_update().filter(user=user).first()
    if device is not None and device.state == AdminMFADevice.State.CONFIRMED:
        raise ValidationError("An administrative MFA device is already confirmed.")

    if device is None:
        device = AdminMFADevice.objects.create(
            user=user,
            encrypted_secret=encrypted_secret,
            state=AdminMFADevice.State.PENDING,
            credential_version=1,
        )
    else:
        device.encrypted_secret = encrypted_secret
        device.state = AdminMFADevice.State.PENDING
        device.confirmed_at = None
        device.last_accepted_timestep = None
        device.credential_version += 1
        device.save(
            update_fields=[
                "encrypted_secret",
                "state",
                "confirmed_at",
                "last_accepted_timestep",
                "credential_version",
                "updated_at",
            ]
        )
        device.recovery_codes.all().delete()

    _audit("admin_mfa_enrollment_started", user=user, request=request)
    return {
        "secret": secret,
        "provisioning_uri": _provisioning_uri(user, secret),
        "credential_version": device.credential_version,
    }


@transaction.atomic
def confirm_enrollment(user, code, *, request=None):
    device = AdminMFADevice.objects.select_for_update().filter(user=user).first()
    if device is None or device.state != AdminMFADevice.State.PENDING:
        raise ValidationError("There is no pending administrative MFA enrollment.")

    secret = _decrypt_secret(device)
    timestep = _matching_timestep(secret, code)
    if timestep is None:
        _audit(
            "admin_mfa_enrollment_failed",
            user=user,
            request=request,
            reason="invalid_code",
            outcome="denied",
        )
        return None

    device.state = AdminMFADevice.State.CONFIRMED
    device.confirmed_at = timezone.now()
    device.last_accepted_timestep = timestep
    device.credential_version += 1
    device.save(
        update_fields=[
            "state",
            "confirmed_at",
            "last_accepted_timestep",
            "credential_version",
            "updated_at",
        ]
    )

    recovery_codes = [
        secrets.token_hex(16)
        for _ in range(settings.MINI_ADMIN_MFA_RECOVERY_CODE_COUNT)
    ]
    AdminMFARecoveryCode.objects.bulk_create(
        [
            AdminMFARecoveryCode(
                device=device,
                code_digest=hashlib.sha256(code.encode("ascii")).hexdigest(),
            )
            for code in recovery_codes
        ]
    )
    _audit("admin_mfa_enrollment_confirmed", user=user, request=request)
    return recovery_codes


@transaction.atomic
def verify_login_challenge(user, code, *, request=None):
    device = AdminMFADevice.objects.select_for_update().filter(user=user).first()
    if device is None or device.state != AdminMFADevice.State.CONFIRMED:
        _audit(
            "admin_mfa_login_failed",
            user=user,
            request=request,
            reason="factor_not_confirmed",
            outcome="denied",
        )
        return False

    secret = _decrypt_secret(device)
    timestep = _matching_timestep(secret, code)
    if (
        timestep is None
        or (
            device.last_accepted_timestep is not None
            and timestep <= device.last_accepted_timestep
        )
    ):
        _audit(
            "admin_mfa_login_failed",
            user=user,
            request=request,
            reason="invalid_or_replayed_code",
            outcome="denied",
        )
        return False

    device.last_accepted_timestep = timestep
    device.save(update_fields=["last_accepted_timestep", "updated_at"])
    _audit("admin_mfa_login_succeeded", user=user, request=request)
    return True


def _normalized_recovery_code(code):
    if not isinstance(code, str):
        return ""
    return "".join(character for character in code.strip().lower() if character.isalnum())


@transaction.atomic
def consume_recovery_code(user, code, *, request=None):
    device = AdminMFADevice.objects.select_for_update().filter(user=user).first()
    if device is None or device.state != AdminMFADevice.State.CONFIRMED:
        _audit(
            "admin_mfa_recovery_failed",
            user=user,
            request=request,
            reason="factor_not_confirmed",
            outcome="denied",
        )
        return False

    normalized = _normalized_recovery_code(code)
    digest = hashlib.sha256(normalized.encode("ascii", errors="ignore")).hexdigest()
    recovery = (
        AdminMFARecoveryCode.objects.select_for_update()
        .filter(device=device, code_digest=digest, consumed_at__isnull=True)
        .first()
    )
    if recovery is None or len(normalized) != 32:
        _audit(
            "admin_mfa_recovery_failed",
            user=user,
            request=request,
            reason="invalid_or_consumed_code",
            outcome="denied",
        )
        return False

    recovery.consumed_at = timezone.now()
    recovery.save(update_fields=["consumed_at"])
    device.credential_version += 1
    device.save(update_fields=["credential_version", "updated_at"])
    _audit("admin_mfa_recovery_succeeded", user=user, request=request)
    return True


@transaction.atomic
def reset_or_disable(*, user, actor, reason, request=None):
    reason = (reason or "").strip().lower()
    is_superuser = bool(getattr(actor, "is_active", False) and actor.is_superuser)
    is_authorized_manager = bool(
        getattr(actor, "is_active", False)
        and is_mini_admin_manager(actor)
        and can_manage_target(actor, user)
    )
    if not (is_superuser or is_authorized_manager):
        raise PermissionDenied("An active administrative manager is required.")
    if reason not in MFA_RESET_REASONS:
        raise ValidationError("Select an approved reason to reset administrative MFA.")

    device = AdminMFADevice.objects.select_for_update().filter(user=user).first()
    if device is not None:
        device.encrypted_secret = b""
        device.state = AdminMFADevice.State.DISABLED
        device.confirmed_at = None
        device.last_accepted_timestep = None
        device.credential_version += 1
        device.save(
            update_fields=[
                "encrypted_secret",
                "state",
                "confirmed_at",
                "last_accepted_timestep",
                "credential_version",
                "updated_at",
            ]
        )
        device.recovery_codes.all().delete()

    _audit(
        "admin_mfa_reset",
        user=user,
        actor=actor,
        request=request,
        reason=reason,
    )
    return device


def confirmed_credential_version(user):
    device = (
        AdminMFADevice.objects.filter(
            user=user,
            state=AdminMFADevice.State.CONFIRMED,
        )
        .only("credential_version")
        .first()
    )
    return device.credential_version if device is not None else None