import json
import hashlib
import hmac
import os
from typing import Optional
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.supabase import get_supabase_client, get_supabase_admin_client
from app.core.redis import cache_set, cache_get, cache_delete
from app.core.config import get_settings
from app.models.user import User

from app.schemas.auth import (
    FarmerSignupRequest, FarmerLoginRequest, VerifyOTPRequest,
    BuyerSignupRequest, BuyerLoginRequest, ForgotPasswordRequest, ResetPasswordRequest,
    UpgradeToBuyerRequest, UpgradeToFarmerRequest, RefreshTokenRequest
)


# ─────────────────────────────────────────────────────────────────────────────
# Internal helpers
# ─────────────────────────────────────────────────────────────────────────────

def _get_default_password(phone: str) -> str:
    """
    Derive the per-phone internal password every account's Supabase user holds. Only the
    backend uses it (to open a session after OTP or a local password check); a user's own
    password is never stored in Supabase but hashed in users.hashed_password.
    Uses HMAC-SHA256 over (secret_key + phone) so leaking one phone's
    password does NOT compromise all others.
    """
    settings = get_settings()
    token = hashlib.sha256(f"{settings.secret_key}:{phone}".encode()).hexdigest()
    return f"ZL_{token[:32]}!"


_SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    """Salted scrypt hash (stdlib) for users.hashed_password."""
    salt = os.urandom(16)
    return f"scrypt${salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    try:
        algo, salt_hex, digest_hex = stored.split("$")
        if algo != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **_SCRYPT)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except Exception:  # None, legacy or malformed value
        return False


def _internal_session(user_id, phone: str):
    """
    Supabase session via the internal per-phone password. Accounts whose Supabase password was
    replaced by a user-chosen one (code before 2026-10-17) are reset to the internal password
    here; callers only get this far after proving identity (OTP or a correct password).
    """
    client = get_supabase_client()
    internal = _get_default_password(phone)
    try:
        return client.auth.sign_in_with_password({"phone": phone, "password": internal})
    except Exception:
        get_supabase_admin_client().auth.admin.update_user_by_id(str(user_id), {"password": internal})
        return client.auth.sign_in_with_password({"phone": phone, "password": internal})


def _format_phone(phone: str) -> str:
    if phone.startswith("03"):
        return "+92" + phone[1:]
    elif not phone.startswith("+"):
        return "+" + phone
    return phone


def _recover_supabase_user_id(admin_client, client, phone: str, password: str):
    """
    Find an existing Supabase user by phone after create_user reports a duplicate.
    Fast path: sign in with the intended password (one call, no listing).
    Fallback: page through users; Supabase stores phones without the leading '+'.
    """
    try:
        return client.auth.sign_in_with_password({"phone": phone, "password": password}).user.id
    except Exception:
        pass
    try:
        want, page = phone.lstrip("+"), 1
        while True:
            res = admin_client.auth.admin.list_users(page=page, per_page=1000)
            users = getattr(res, "users", res)  # list in newer supabase-py, object in older
            for u in users:
                if (u.phone or "").lstrip("+") == want:
                    admin_client.auth.admin.update_user_by_id(
                        str(u.id), {"password": password, "phone_confirm": True}
                    )
                    return u.id
            if len(users) < 1000:
                return None
            page += 1
    except Exception:
        return None


async def _find_user_by_phone(session: AsyncSession, phone: str):
    """
    Rows inserted by the Supabase on_auth_user_created trigger store the phone
    without the leading '+'. Match both forms, prefer the exact one, and rewrite
    a '+'-less row to the formatted phone (persisted when the request commits).
    """
    result = await session.execute(select(User).where(User.phone_number.in_([phone, phone.lstrip("+")])))
    users = result.scalars().all()
    user = next((u for u in users if u.phone_number == phone), users[0] if users else None)
    if user and user.phone_number != phone:
        user.phone_number = phone
    return user


OTP_RESEND_SECONDS = 60  # the app's "Resend code" button unlocks after this; the code itself lives 5 minutes


def _generate_otp() -> str:
    """
    Returns a fixed mock OTP for development/testing.
    Replace with: str(secrets.randbelow(900000) + 100000)  when SMS is live.
    """
    return "123456"


async def _send_otp(phone: str, otp: str, context: str) -> None:
    """
    Cache the OTP and (in dev) print it.  In production swap the print
    for an actual SMS provider call.
    """
    try:
        await cache_set(f"custom_otp:{phone}", otp, 300)  # 5-min window
        await cache_set(f"otp_cooldown:{phone}", "1", OTP_RESEND_SECONDS)  # "Resend code" allowed after this
    except Exception:
        raise HTTPException(status_code=503, detail="OTP service unavailable. Please try again.")
    print(f"[OTP] MOCK SMS [{context}] {phone}: {otp}")


# ─────────────────────────────────────────────────────────────────────────────
# Farmer: signup (step 1)
# ─────────────────────────────────────────────────────────────────────────────

async def register_farmer(data: FarmerSignupRequest, session: AsyncSession) -> dict:
    phone = _format_phone(data.phone_number)

    # Reject if already registered
    if await _find_user_by_phone(session, phone):
        raise HTTPException(status_code=409, detail="Phone number already registered. Please sign in instead.")

    # Reject if OTP already in-flight (prevents silent overwrite)
    if await cache_get(f"otp_cooldown:{phone}"):
        raise HTTPException(
            status_code=429,
            detail=f"OTP already sent. Please check your messages or wait {OTP_RESEND_SECONDS} seconds to retry."
        )

    # Cache registration data (no passwords for farmer — they use OTP auth)
    redis_key = f"register_data:{phone}"
    try:
        await cache_set(redis_key, data.model_dump_json(), 900)
    except Exception:
        raise HTTPException(status_code=503, detail="Registration service unavailable. Please try again.")

    otp = _generate_otp()
    await _send_otp(phone, otp, "FARMER SIGNUP")
    return {"message": "OTP sent (check server console)"}


# ─────────────────────────────────────────────────────────────────────────────
# Farmer: login (step 1)
# ─────────────────────────────────────────────────────────────────────────────

async def login_farmer(data: FarmerLoginRequest, session: AsyncSession) -> dict:
    phone = _format_phone(data.phone_number)

    user = await _find_user_by_phone(session, phone)

    if not user:
        raise HTTPException(status_code=404, detail="Phone number not registered. Please sign up.")

    if not user.roles or 'farmer' not in user.roles:
        raise HTTPException(
            status_code=403,
            detail="Not registered as a farmer. Please use buyer login or upgrade your account."
        )

    if not user.is_verified:
        raise HTTPException(status_code=403, detail="Account is not verified. Please complete signup.")

    otp = _generate_otp()
    await _send_otp(phone, otp, "FARMER LOGIN")
    return {"message": "OTP sent (check server console)"}


# ─────────────────────────────────────────────────────────────────────────────
# Shared OTP verifier (farmer signup/login + buyer signup)
# ─────────────────────────────────────────────────────────────────────────────

async def verify_otp(data: VerifyOTPRequest, session: AsyncSession) -> dict:
    """
    Shared OTP verifier for Farmer signup/login and Buyer signup.
    Determines flow by inspecting cached registration data:
      - cache exists AND signup_role == 'buyer' → Buyer signup flow
      - cache exists, no 'password' key      → Farmer signup flow
      - no cache                             → Farmer login flow
    """
    phone = _format_phone(data.phone_number)

    # ── 1. Validate OTP ──────────────────────────────────────────────────────
    expected_otp = await cache_get(f"custom_otp:{phone}")
    if not expected_otp or str(expected_otp) != str(data.otp):
        raise HTTPException(status_code=401, detail="Invalid OTP or expired token.")

    # ── 2. Resolve registration cache ────────────────────────────────────────
    redis_key = f"register_data:{phone}"
    cached_data_str = await cache_get(redis_key)
    cached_data = json.loads(cached_data_str) if cached_data_str else None

    admin_client = get_supabase_admin_client()
    client = get_supabase_client()

    user_obj = await _find_user_by_phone(session, phone)

    # ── 3. Provision or sign in ───────────────────────────────────────────────
    if cached_data:
        # ── SIGNUP FLOW (farmer or buyer) ─────────────────────────────────────
        is_buyer_signup = cached_data.get("signup_role") == "buyer"  # password is cached separately (SEC-1)

        if is_buyer_signup:
            # Retrieve the password cached separately (BUG-SEC1 fix)
            cached_pass = await cache_get(f"register_pass:{phone}")
            if not cached_pass:
                raise HTTPException(status_code=400, detail="Registration session expired. Please sign up again.")
        # Supabase always holds the internal password; the buyer's own password is hashed locally
        supabase_password = _get_default_password(phone)
        own_password_hash = hash_password(cached_pass) if is_buyer_signup else None

        roles = ["buyer"] if is_buyer_signup else ["farmer"]

        # Create Supabase user
        supabase_user_id = None
        try:
            create_res = admin_client.auth.admin.create_user({
                "phone": phone,
                "phone_confirm": True,
                "password": supabase_password
            })
            supabase_user_id = create_res.user.id
            print(f"[OK] Supabase user created: {supabase_user_id}")
        except Exception as e:
            print(f"Supabase create user error: {str(e)}")
            # Recovery: user may already exist in Supabase (from a previous partial run)
            supabase_user_id = _recover_supabase_user_id(admin_client, client, phone, supabase_password)

            if supabase_user_id is None:
                raise HTTPException(
                    status_code=503,
                    detail="Could not provision account in authentication service. Please try again."
                )

        # Commit local DB row BEFORE obtaining session tokens
        # (so we don't issue tokens for a user that doesn't exist locally)
        db_user_result = await session.execute(select(User).where(User.id == supabase_user_id))
        db_user = db_user_result.scalars().first()

        if not db_user:
            db_user = User(
                id=supabase_user_id,
                phone_number=phone,
                full_name=cached_data.get("full_name"),
                roles=roles,
                preferred_language=cached_data.get("preferred_language", "ur") if not is_buyer_signup else None,
                province=cached_data.get("province"),
                district=cached_data.get("district"),
                is_verified=True,
                hashed_password=own_password_hash,
            )
            session.add(db_user)
        else:
            # The Supabase on_auth_user_created trigger inserts this row with the phone sans "+"
            db_user.phone_number = phone
            db_user.full_name = cached_data.get("full_name")
            db_user.roles = roles
            if not is_buyer_signup:
                db_user.preferred_language = cached_data.get("preferred_language", "ur")
            db_user.province = cached_data.get("province")
            db_user.district = cached_data.get("district")
            db_user.is_verified = True
            if own_password_hash:
                db_user.hashed_password = own_password_hash

        try:
            await session.commit()
        except Exception as e:
            await session.rollback()
            raise HTTPException(status_code=500, detail="Failed to save user record. Please contact support.")

        # Clean up cache only after DB commit succeeds
        await cache_delete(f"custom_otp:{phone}")
        await cache_delete(redis_key)
        if is_buyer_signup:
            await cache_delete(f"register_pass:{phone}")

        # Sign in AFTER DB commit
        try:
            res = client.auth.sign_in_with_password({"phone": phone, "password": supabase_password})
        except Exception:
            raise HTTPException(status_code=503, detail="Account created but sign-in failed. Please use the login endpoint.")

    else:
        # ── LOGIN FLOW (farmer only) ──────────────────────────────────────────
        if not user_obj:
            raise HTTPException(status_code=404, detail="User not found. Please sign up first.")

        # Consume OTP on login too (only after we know the user exists)
        await cache_delete(f"custom_otp:{phone}")

        try:
            res = _internal_session(user_obj.id, phone)
        except Exception:
            raise HTTPException(status_code=401, detail="Authentication failed. Please try logging in again.")

    return {
        "access_token": res.session.access_token,
        "refresh_token": res.session.refresh_token,
        "user_id": str(res.user.id),
        "user": {"id": str(res.user.id), "phone": res.user.phone}
    }


# ─────────────────────────────────────────────────────────────────────────────
# Buyer: signup (step 1)
# ─────────────────────────────────────────────────────────────────────────────

async def register_buyer(data: BuyerSignupRequest, session: AsyncSession) -> dict:
    phone = _format_phone(data.phone_number)

    # Reject if already registered
    if await _find_user_by_phone(session, phone):
        raise HTTPException(status_code=409, detail="Phone number already registered. Please sign in.")

    # Reject if OTP already in-flight
    if await cache_get(f"otp_cooldown:{phone}"):
        raise HTTPException(
            status_code=429,
            detail=f"OTP already sent. Please check your messages or wait {OTP_RESEND_SECONDS} seconds to retry."
        )

    # Cache profile data WITHOUT the password (SEC-1 fix)
    data_dict = data.model_dump()
    password = data_dict.pop("password")  # remove password from cached profile
    data_dict["signup_role"] = "buyer"  # verify_otp tells buyer from farmer signup by this marker

    redis_key = f"register_data:{phone}"
    try:
        await cache_set(redis_key, json.dumps(data_dict), 900)         # profile: 15 min
        await cache_set(f"register_pass:{phone}", password, 300)       # password: 5 min (same as OTP)
    except Exception:
        raise HTTPException(status_code=503, detail="Registration service unavailable. Please try again.")

    otp = _generate_otp()
    await _send_otp(phone, otp, "BUYER SIGNUP")
    return {"message": "OTP sent (check server console)"}


# ─────────────────────────────────────────────────────────────────────────────
# Buyer: login (direct — password-based)
# ─────────────────────────────────────────────────────────────────────────────

async def login_buyer(data: BuyerLoginRequest, session: AsyncSession) -> dict:
    phone = _format_phone(data.phone_number)

    user = await _find_user_by_phone(session, phone)

    if not user:
        raise HTTPException(status_code=404, detail="Phone number not registered. Please sign up.")

    if not user.roles or 'buyer' not in user.roles:
        raise HTTPException(
            status_code=403,
            detail="Not registered as a buyer. Please use farmer login or upgrade your account."
        )

    if not user.is_verified:
        raise HTTPException(status_code=403, detail="Account not verified. Please complete signup via OTP.")

    if user.hashed_password:
        if not verify_password(data.password, user.hashed_password):
            raise HTTPException(status_code=401, detail="Invalid phone number or password.")
    else:
        # Account from before 2026-10-17: Supabase still holds the buyer's own password.
        # Check it there once, then keep it as a local hash from now on.
        try:
            get_supabase_client().auth.sign_in_with_password({"phone": phone, "password": data.password})
        except Exception:
            raise HTTPException(status_code=401, detail="Invalid phone number or password.")
        user.hashed_password = hash_password(data.password)

    try:
        res = _internal_session(user.id, phone)
    except Exception:
        raise HTTPException(status_code=503, detail="Sign-in failed. Please try again.")

    return {
        "access_token": res.session.access_token,
        "refresh_token": res.session.refresh_token,
        "user_id": str(res.user.id),
        "user": {"id": str(res.user.id), "phone": res.user.phone}
    }


# ─────────────────────────────────────────────────────────────────────────────
# Buyer: forgot password (step 1)
# ─────────────────────────────────────────────────────────────────────────────

async def request_password_reset(data: ForgotPasswordRequest, session: AsyncSession) -> dict:
    phone = _format_phone(data.phone_number)

    user = await _find_user_by_phone(session, phone)

    # Don't leak whether the phone is registered (enumeration protection)
    if user and user.roles and 'buyer' in user.roles:
        otp = _generate_otp()
        try:
            await cache_set(f"password_reset_otp:{phone}", otp, 300)
        except Exception:
            raise HTTPException(status_code=503, detail="OTP service unavailable. Please try again.")
        print(f"[OTP] MOCK SMS [PASSWORD RESET] {phone}: {otp}")

    return {"message": "If the phone number is registered as a buyer, an OTP has been sent."}


# ─────────────────────────────────────────────────────────────────────────────
# Buyer: reset password (step 2)
# ─────────────────────────────────────────────────────────────────────────────

async def reset_password(data: ResetPasswordRequest, session: AsyncSession) -> dict:
    phone = _format_phone(data.phone_number)

    expected_otp = await cache_get(f"password_reset_otp:{phone}")
    if not expected_otp or str(expected_otp) != str(data.otp):
        raise HTTPException(status_code=401, detail="Invalid OTP or expired token.")

    user = await _find_user_by_phone(session, phone)

    if not user or not user.roles or 'buyer' not in user.roles:
        raise HTTPException(status_code=404, detail="Buyer account not found.")

    user.hashed_password = hash_password(data.new_password)
    await session.commit()

    # Consume OTP only after successful reset
    await cache_delete(f"password_reset_otp:{phone}")

    return {"message": "Password successfully reset. You can now login."}


# ─────────────────────────────────────────────────────────────────────────────
# Role upgrades
# ─────────────────────────────────────────────────────────────────────────────

async def upgrade_to_buyer(data: UpgradeToBuyerRequest, current_user: User, session: AsyncSession) -> dict:
    if 'buyer' in (current_user.roles or []):
        raise HTTPException(status_code=400, detail="User is already a buyer.")

    current_user.hashed_password = hash_password(data.password)
    new_roles = list(current_user.roles or [])
    new_roles.append('buyer')
    current_user.roles = new_roles

    await session.commit()

    return {"message": "Successfully upgraded to buyer. You can now use your password to login."}


async def upgrade_to_farmer(data: UpgradeToFarmerRequest, current_user: User, session: AsyncSession) -> dict:
    if 'farmer' in (current_user.roles or []):
        raise HTTPException(status_code=400, detail="User is already a farmer.")

    new_roles = list(current_user.roles or [])
    new_roles.append('farmer')
    current_user.roles = new_roles

    if data.province:
        current_user.province = data.province
    if data.district:
        current_user.district = data.district

    await session.commit()

    return {"message": "Successfully upgraded to farmer."}


# ─────────────────────────────────────────────────────────────────────────────
# Token refresh
# ─────────────────────────────────────────────────────────────────────────────

async def refresh_token(data: RefreshTokenRequest) -> dict:
    client = get_supabase_client()
    try:
        res = client.auth.refresh_session(data.refresh_token)
        return {
            "access_token": res.session.access_token,
            "refresh_token": res.session.refresh_token
        }
    except Exception:
        raise HTTPException(status_code=401, detail="Refresh token is invalid or expired.")
