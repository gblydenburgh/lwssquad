# Alliance Squad Tracker

A lightweight Flask web application for tracking up to four squads per Last War Survival alliance member. Players can create an account, manage their own squads, and see the full alliance roster with power levels.

## Features
- Self-service registration, login, logout, password updates, and HQ tracking.
- Personal dashboard to add, edit, or remove squads A–D (maximum of four per member) and record HQ level.
- Admin panel to create users, reset credentials, elevate privileges, and manage any member's squads/HQ data.
- Alliance-wide directory that aggregates every member's squads and power levels.

## Getting Started

### 1. Install dependencies
This project uses the `uv` toolchain, but any modern Python 3.12+ environment works.

Using uv:
```bash
uv sync
```

Using pip:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### 2. Run the app
With an environment activated:
```bash
python3 main.py
```

The server defaults to http://127.0.0.1:5000. Set `VS_DATA_SECRET_KEY` for production sessions or `VS_DATA_DATABASE_URL` to point at a different database path if desired.

> On first launch the app seeds a default admin account (`admin` / `admin`). You must change this password on first login; the UI will enforce it automatically.
> The seeded `admin` account is for administrative tasks only: it cannot manage squads, set an HQ level, or appear in alliance reports.

### 3. Initialize a fresh SQLite database
To wipe and recreate the local SQLite database (and seed the default admin again):
```bash
python3 main.py init-db
```
This command only supports SQLite URLs; for other databases run migrations manually.

### 4. Create accounts & squads
1. Register a new alliance member.
2. Log in and add each squad with its power score.
3. Use the "Alliance Overview" page to review every member's squads.

## Configuration
- `VS_DATA_SECRET_KEY`: overrides the default Flask secret key.
- `VS_DATA_DATABASE_URL`: alternate SQLAlchemy database URL (defaults to `sqlite:///vs_squads.db`).

## Development notes
- Database tables auto-create on first run.
- Feel free to adjust templates in `templates/` for custom styling or branding.
