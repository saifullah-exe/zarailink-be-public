from fastapi import APIRouter

# ZaraiBot chat is not built yet. An empty router makes every path under its prefix a plain 404;
# the old catch-all stub referenced an undefined TAG and returned 500 on every request.
router = APIRouter()
