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

## Production Hosting

### Apache + mod_wsgi (HTTPS)
1. Install mod_wsgi (`apt install libapache2-mod-wsgi-py3`) and enable it (`a2enmod wsgi`).
2. Create a virtualenv, install app dependencies (`pip install -e /path/to/vs_data`).
3. Add `/var/www/vs_data/vs_data.wsgi`:
   ```python
   import os
   os.environ.setdefault("VS_DATA_SECRET_KEY", "change-me")
   os.environ.setdefault("VS_DATA_DATABASE_URL", "sqlite:////var/www/vs_data/vs_squads.db")

   from main import app as application
   ```
4. Configure Apache virtual host (enable TLS with real certificate paths):
   ```apache
   <VirtualHost *:443>
       ServerName your.domain
       SSLEngine on
       SSLCertificateFile /etc/letsencrypt/live/your.domain/fullchain.pem
       SSLCertificateKeyFile /etc/letsencrypt/live/your.domain/privkey.pem

       WSGIDaemonProcess vs_data python-home=/var/www/vs_data/venv python-path=/var/www/vs_data
       WSGIScriptAlias / /var/www/vs_data/vs_data.wsgi process-group=vs_data application-group=%{GLOBAL}

       <Directory /var/www/vs_data>
           Require all granted
       </Directory>

       Alias /static/ /var/www/vs_data/static/
       <Directory /var/www/vs_data/static>
           Require all granted
       </Directory>

       ErrorLog ${APACHE_LOG_DIR}/vs_data_error.log
       CustomLog ${APACHE_LOG_DIR}/vs_data_access.log combined
   </VirtualHost>
   ```
5. Obtain certificates (`certbot --apache -d your.domain`) or configure existing ones, then reload Apache.

### Nginx + Gunicorn (HTTPS)
1. Create a virtualenv, install dependencies, and add Gunicorn (`pip install gunicorn`).
2. Run Gunicorn under systemd `/etc/systemd/system/vs_data.service`:
   ```ini
   [Unit]
   Description=Alliance Squad Tracker
   After=network.target

   [Service]
   Type=simple
   WorkingDirectory=/var/www/vs_data
   Environment="VS_DATA_SECRET_KEY=change-me"
   ExecStart=/var/www/vs_data/venv/bin/gunicorn --bind 127.0.0.1:8000 main:app
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```
3. Configure Nginx reverse proxy with TLS:
   ```nginx
   server {
       listen 443 ssl;
       server_name your.domain;

       ssl_certificate /etc/letsencrypt/live/your.domain/fullchain.pem;
       ssl_certificate_key /etc/letsencrypt/live/your.domain/privkey.pem;

       location /static/ {
           alias /var/www/vs_data/static/;
       }

       location / {
           proxy_pass http://127.0.0.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-Proto https;
       }
   }

   server {
       listen 80;
       server_name your.domain;
       return 301 https://$host$request_uri;
   }
   ```
4. Obtain certificates (`certbot --nginx -d your.domain`), reload Nginx, and enable the Gunicorn systemd service.

In both setups run `python3 main.py init-db` once per environment to recreate the SQLite database and seed administrative access.

### Let's Encrypt Certificates
1. Install Certbot and the plugin for your web server (`apt install certbot python3-certbot-apache` or `python3-certbot-nginx`).
2. Stop any temporary HTTP servers running on :80, then obtain a certificate for your domain. Examples:
   - Apache: `certbot --apache -d your.domain`
   - Nginx: `certbot --nginx -d your.domain`
   - Standalone/webroot: `certbot certonly --webroot -w /var/www/vs_data/static -d your.domain`
3. After Certbot updates your virtual host, reload the web server (`systemctl reload apache2` or `systemctl reload nginx`).
4. Verify scheduled renewals (`systemctl list-timers | grep certbot`) and run a dry-run once (`certbot renew --dry-run`) to confirm automation is working. Certificates renew automatically when within 30 days of expiration.


## Configuration
- `VS_DATA_SECRET_KEY`: overrides the default Flask secret key.
- `VS_DATA_DATABASE_URL`: alternate SQLAlchemy database URL (defaults to `sqlite:///vs_squads.db`).

## Development notes
- Database tables auto-create on first run.
- Feel free to adjust templates in `templates/` for custom styling or branding.
