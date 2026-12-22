# Architecture

Three containers, two user-defined Docker networks, and one published port.

```mermaid
flowchart LR
    user["Browser / curl<br/>(host computer)"]

    subgraph docker["Docker host (docker compose project: medclinic)"]
        direction LR
        subgraph frontend["network: frontend"]
            nginx["nginx<br/>reverse proxy<br/>container port 80"]
        end
        api["api<br/>FastAPI + uvicorn<br/>container port 8000<br/>(attached to both networks)"]
        subgraph backend["network: backend (internal)"]
            db[("db<br/>PostgreSQL 16<br/>container port 5432")]
        end
        vol[["volume: pgdata"]]
    end

    user -- "host port 8080 -> 80<br/>(the only published port)" --> nginx
    nginx -- "/api/* -> http://api:8000/*" --> api
    api -- "db:5432" --> db
    db --- vol
```

The `api` box sits on the border of the two networks: it is a member of both `frontend` and
`backend`. `nginx` is only on `frontend`, `db` is only on `backend`.

## Containers

| Container | Image | Networks | Port inside | Published to the host | Health check |
|-----------|-------|----------|-------------|-----------------------|--------------|
| `nginx` | `nginx:1.27-alpine` | frontend | 80 | **8080:80** | none (starts after `api` is healthy) |
| `api` | built from `Dockerfile` (`python:3.12-slim`, non-root) | frontend, backend | 8000 | no | `/health` must answer with `"db": "ok"` |
| `db` | `postgres:16` | backend | 5432 | no | `pg_isready` |

## Networks

| Network | Members | Purpose |
|---------|---------|---------|
| `frontend` | nginx, api | Traffic from the proxy to the API. |
| `backend` (`internal: true`) | api, db | Traffic from the API to the database. Internal means it has no route to the outside world. |

Because `nginx` and `db` share no network, nginx cannot resolve the name `db` or reach port 5432.
Because only nginx publishes a port, the API (8000) and the database (5432) are not reachable from
the host directly, only through nginx on `http://localhost:8080/api/...`.

## Start order

`db` becomes healthy, then `api` starts and becomes healthy (it checks that it can reach the
database), then `nginx` starts. This is done with `depends_on` and `condition: service_healthy`.

## Data

The database files are stored in the named volume `pgdata`, so they survive
`docker compose down` and restarts. Only `docker compose down --volumes` deletes them.
`sql/schema.sql` is mounted in `/docker-entrypoint-initdb.d/` and creates the tables the first
time the volume is empty.
