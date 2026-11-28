import asyncio

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from app.core.config import get_settings
from app.core.database import get_db
from app.models.user import User
from app.core.supabase import get_supabase_client

settings = get_settings()

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

async def get_current_user(token: str = Depends(oauth2_scheme), db: AsyncSession = Depends(get_db)) -> User:
    """Verify token via Supabase and fetch the local User record."""
    if not token:
        # get_supabase_client() is a single cached client shared by every request.
        # Its auth.get_user() falls back to the client's own stored session when
        # given a falsy token instead of rejecting it, so an empty bearer token
        # would otherwise authenticate as whoever last logged in on this process.
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated")
    try:
        client = get_supabase_client()
        # the Supabase SDK call is blocking HTTP; in a thread it no longer stalls every other request (audit A5)
        supabase_user = await asyncio.to_thread(client.auth.get_user, token)
        user_id_str = str(supabase_user.user.id)
    except Exception:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
        
    result = await db.execute(select(User).where(User.id == user_id_str))
    user = result.scalars().first()
    
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
        
    return user

async def get_current_farmer(current_user: User = Depends(get_current_user)) -> User:
    user_roles = current_user.roles or []
    if 'farmer' not in user_roles and 'admin' not in user_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return current_user

async def get_current_buyer(current_user: User = Depends(get_current_user)) -> User:
    user_roles = current_user.roles or []
    if 'buyer' not in user_roles and 'admin' not in user_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return current_user

async def get_current_admin(current_user: User = Depends(get_current_user)) -> User:
    user_roles = current_user.roles or []
    if 'admin' not in user_roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
    return current_user
