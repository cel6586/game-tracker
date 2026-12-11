""" Security for API.  Password encryption, token to verify
    users, and code verification """

import secrets
from datetime import UTC, datetime, timedelta

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")
password_hash = PasswordHash.recommended()

def hash_password(paswd: str) -> str:
    """Hashes a password.

    Args:
        paswd: The plain text password.

    Returns:
        The password hash.
    """
    return password_hash.hash(paswd)

def verify_password(paswd: str, hashed: str) -> bool:
    """Checks a password against a stored hash.

    Args:
        paswd: The plain text password the user typed.
        hashed: The stored password hash.

    Returns:
        True if they match, otherwise False.
    """
    return password_hash.verify(paswd, hashed)

def create_token(user_id: int) -> str:
    """Creates a JWT token for a logged in user.

    Args:
        user_id: ID of the user.

    Returns:
        The signed token.
    """
    expires = (datetime.now(UTC) +
               timedelta(minutes=settings.access_token_expire_minutes))
    # sub is the user id, jwt checks exp when decoding
    payload = {"sub": str(user_id), "exp": expires}
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)

def decode_token(token: str) -> int:
    """Decodes a JWT token.

    Args:
        token: The signed token.

    Returns:
        The user ID in the token.

    Raises:
        jwt.InvalidTokenError: If the token is invalid or expired.
        KeyError: If the token has no user ID.
        ValueError: If the user ID is not a number.
    """
    payload = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
    return int(payload["sub"])

def get_current_user(token: str = Depends(oauth2_scheme),
                     db: Session = Depends(get_db)):
    """Finds the user a token belongs to.

    Args:
        token: The token sent with the request.
        db: Database session.

    Returns:
        The logged in user.

    Raises:
        HTTPException: 401 if the token is bad or the user is gone.
    """
    try:
        user_id = decode_token(token)
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    # look the user up every time so a deleted account stops working right away
    user = db.scalars(select(User).where(User.id == user_id)).first()
    if user is None:
        raise HTTPException(status_code=401, detail="User not found")
    return user

def check_signup_code(code: str) -> bool:
    """Checks a signup code against the configured one.

    Args:
        code: The code the user entered.

    Returns:
        True if it matches. False if not, or if none is set.
    """
    if not settings.signup_code:
        return False
    return secrets.compare_digest(code.encode(), settings.signup_code.encode())