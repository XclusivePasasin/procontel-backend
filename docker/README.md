# Procontel Database

This folder contains the local MySQL database setup for the Procontel backend.

## Start database

```powershell
docker-compose -f docker/docker-compose.yml up -d
```

## Stop database

```powershell
docker-compose -f docker/docker-compose.yml down
```

## Django database defaults

- Database: `procontel`
- User: `procontel`
- Port: `3306`

The Django settings also support `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, and `DJANGO_SECRET_KEY` environment variables.
