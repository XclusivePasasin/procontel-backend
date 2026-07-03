# Backend Procontel - Django API

Backend for Procontel, built with Django, Django REST Framework, MySQL, and JWT authentication.

## Requirements

- Python `>= 3.13`
- Docker Desktop for the local MySQL database
- `uv` recommended, or standard `pip` + `venv`

## Local Database

Start MySQL with Docker:

```powershell
docker-compose -f docker\docker-compose.yml up -d
```

Default local values:

- Database: `procontel`
- User: `procontel`
- Host: `127.0.0.1`
- Port: `3306`

Configuration can be overridden with environment variables:

- `DB_NAME`
- `DB_USER`
- `DB_PASSWORD`
- `DB_HOST`
- `DB_PORT`
- `DJANGO_SECRET_KEY`

See [docker/.env.example](docker/.env.example).

## Install Dependencies

Using `uv`:

```bash
uv sync
```

Using standard Python on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Django Commands

Run migrations:

```powershell
python manage.py migrate
```

Create a superuser:

```powershell
python manage.py createsuperuser
```

Run the development server:

```powershell
python manage.py runserver
```

Run tests:

```powershell
python manage.py test
```

## API Docs

- Swagger UI: http://127.0.0.1:8000/api/schema/docs/
- ReDoc: http://127.0.0.1:8000/api/schema/redoc/
- Admin: http://127.0.0.1:8000/admin/
- JWT Login: `/api/token/`
- JWT Refresh: `/api/token/refresh/`

## Main API Modules

- Squads: `/api/squads/`
- Inventory: `/api/inventory/`
- Inventory documents: `/api/inventory-documents/`
