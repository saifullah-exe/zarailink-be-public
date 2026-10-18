# ZaraiLink Backend

AI-powered agricultural platform backend built with FastAPI.

## Prerequisites

- Python 3.11+
- pip

## Setup

1. Copy `.env.example` to `.env` and fill in your credentials:
   ```bash
   cp .env.example .env
   ```

2. Create a virtual environment:
   ```bash
   python -m venv venv
   ```

3. Activate the virtual environment:
   ```bash
   # Windows (PowerShell)
   .\venv\Scripts\Activate.ps1

   # Windows (CMD)
   venv\Scripts\activate.bat

   # macOS / Linux
   source venv/bin/activate
   ```

4. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

## Running the Server

```bash
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

The API will be available at `http://localhost:8000`

## API Docs

In development mode, Swagger docs are available at `http://localhost:8000/docs`

## Project Structure

```
app/
├── api/v1/          # Route handlers
├── models/          # SQLAlchemy ORM models
├── schemas/         # Pydantic request/response schemas
├── services/        # Business logic
└── core/            # Config, database, redis, auth
```

## Key Files

| File | Purpose |
|------|---------|
| `pyproject.toml` | Project metadata & locked dependencies (like package.json) |
| `requirements.txt` | Pip-installable dependency list (like package-lock.json) |
| `.env.example` | Environment variable template |
| `alembic.ini` | Database migration config |

## Database Migrations

**Only Saif Ullah runs migrations.** To create a new migration:

```bash
alembic revision --autogenerate -m "description"
alembic upgrade head
```

## Infrastructure

- **Database**: Supabase PostgreSQL (cloud-hosted)
- **Cache**: Upstash Redis (cloud-hosted)
- **Storage**: Cloudinary
