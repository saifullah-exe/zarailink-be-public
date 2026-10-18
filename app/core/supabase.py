from functools import lru_cache
from supabase import create_client, Client
from app.core.config import get_settings

settings = get_settings()

@lru_cache(maxsize=1)
def get_supabase_client() -> Client:
    """Returns a cached Supabase client (anonymous key)."""
    return create_client(settings.supabase_url, settings.supabase_anon_key)

@lru_cache(maxsize=1)
def get_supabase_admin_client() -> Client:
    """Returns a cached Supabase admin client (service role key)."""
    return create_client(settings.supabase_url, settings.supabase_service_role_key)
