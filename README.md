# My Diary — Personal Digital Diary

A lightweight Flask + SQLite diary with a responsive lavender dashboard, per-user accounts, entry search, monthly calendar, JSON API, and local backups. SQLite can be stored on a persistent volume when hosted.

## Run locally

```bash
cd personal-digital-diary
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open <http://127.0.0.1:5000>, create an account at `/signup`, and sign in. The database and user tables are created automatically next to `app.py`. Use `DATABASE_PATH` to choose another persistent location. For the requested demonstration data, run `python app.py --seed-demo` once before starting the server; it inserts the three sample entries only when the database is empty. Pre-existing unowned entries are preserved and assigned to the first account created after migration.

For production, set a private random `SECRET_KEY`. Example:

```bash
export SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
gunicorn --workers 2 --bind 127.0.0.1:8000 app:app
```

`APP_ENV=production` requires a private `SECRET_KEY` and enables safer session-cookie defaults. User passwords are hashed with Werkzeug; sessions and form submissions are protected. Do not expose Flask's development server to the public internet.

## Features

- Add, read, edit, and permanently delete diary entries with server-side validation.
- Search titles and descriptions; filter by a specific date or month.
- Calendar with linked entry dates, plus dashboard totals and recent entries.
- White-and-lavender responsive theme with original pastel diary illustrations.
- Individual accounts; each user's diary entries are isolated from other accounts.
- Download all records as a JSON backup at **Settings → Download a backup**.
- Parameterized SQLite queries and auto-created `diary_entries` table.

### REST-style API

- `GET /api/entries` — list entries
- `POST /api/entries` — create JSON entry (`date`, `title`, `description`; include session CSRF token as `X-CSRF-Token`)
- `GET /api/entries/<id>` — read entry
- `PUT` or `PATCH /api/entries/<id>` — update entry
- `DELETE /api/entries/<id>` — delete entry

The browser UI uses `/login`, `/signup`, `/logout`, `/dashboard` (also `/`), and the existing diary routes (`/entries`, `/add`, `/edit/<id>`, `/entry/<id>`, `/delete/<id>`, `/search`, `/calendar`).

## Deploy to Railway

The app is configured to run on Railway using Gunicorn. Railway's generated domain provides HTTPS. Attach a persistent volume before using the app so SQLite data survives redeploys.

1. Push this project to a GitHub repository, then create a Railway project from that repository. Set the service root directory to `personal-digital-diary` if the repository contains this project in a subdirectory.
2. In the Railway service settings, add a volume mounted at `/data`.
3. Add these service variables in Railway:

   ```text
   APP_ENV=production
   HTTPS_ENABLED=true
   DATABASE_PATH=/data/personal_diary.db
   SECRET_KEY=<a-long-random-secret>
   ```

   Generate a secret locally with `python3 -c 'import secrets; print(secrets.token_hex(32))'` and enter its output directly in Railway's variable editor. Do not commit the secret or share it. Railway supplies `PORT`; the checked-in `railway.toml` binds Gunicorn to it and uses `/login` for the health check.

4. Deploy the service and generate a Railway domain from its networking settings. Open the HTTPS URL, create an account, and test adding an entry. Keep the `/data` volume attached and back up the database regularly.

Railway's filesystem outside the mounted volume is ephemeral. This setup starts with an empty database; a local `personal_diary.db` is not uploaded with the source. Export or otherwise back up any existing diary data before migration.

## Deploy to a Linux cloud VM

Provision a supported Linux VM with a persistent boot/data disk. This repo cannot create a cloud VM or configure your provider account; the following is a deployment recipe for an Ubuntu VM. Keep SQLite on persistent storage, not `/tmp`, and back up the database regularly.

1. Connect to the VM over SSH. Install Python, virtualenv, and Nginx:

   ```bash
   sudo apt update
   sudo apt install -y python3 python3-venv nginx
   ```

2. Copy this project to `/opt/personal-digital-diary`, create a dedicated account, and a persistent writable database directory:

   ```bash
   sudo useradd --system --home /opt/personal-digital-diary --shell /usr/sbin/nologin diary
   sudo mkdir -p /opt/personal-digital-diary /var/lib/personal-digital-diary
   sudo chown -R diary:diary /opt/personal-digital-diary /var/lib/personal-digital-diary
   ```

   Upload/copy the project files to `/opt/personal-digital-diary`, then:

   ```bash
   cd /opt/personal-digital-diary
   sudo -u diary python3 -m venv .venv
   sudo -u diary .venv/bin/pip install -r requirements.txt
   sudo chown -R root:diary /opt/personal-digital-diary
   sudo chmod -R u=rwX,g=rX,o= /opt/personal-digital-diary
   sudo chown -R diary:diary /var/lib/personal-digital-diary
   ```

3. Create a root-only service environment file (do not put credentials in source control). Generate a private Flask secret key:

   ```bash
   python3 -c 'import secrets; print(secrets.token_hex(32))'
   sudo install -m 600 /dev/null /etc/personal-digital-diary.env
   sudoedit /etc/personal-digital-diary.env
   ```

   Add this line in the editor, using the generated value:

   ```text
   SECRET_KEY=the-generated-value
   ```

4. Install and start the supplied systemd service:

   ```bash
   sudo cp deploy/personal-digital-diary.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now personal-digital-diary
   sudo systemctl status personal-digital-diary
   ```

   The service uses Gunicorn on loopback port 8000 and stores its database at `/var/lib/personal-digital-diary/personal_diary.db`. The persistent data directory must remain writable by the `diary` account.

5. Configure Nginx as the public reverse proxy. Create `/etc/nginx/sites-available/personal-digital-diary` with this server block, replacing `diary.example.com` with your domain or VM public IP:

   ```nginx
   server {
       listen 80;
       server_name diary.example.com;

       location / {
           proxy_pass http://127.0.0.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
       }
   }
   ```

   Then enable the site and allow inbound SSH and HTTP (and HTTPS after TLS setup) in both the VM firewall and your cloud provider's network rules. Do not expose port 8000:

   ```bash
   sudo ln -s /etc/nginx/sites-available/personal-digital-diary /etc/nginx/sites-enabled/personal-digital-diary
   sudo nginx -t
   sudo systemctl reload nginx
   sudo ufw allow OpenSSH
   sudo ufw allow 'Nginx HTTP'
   ```

   For a domain, point its DNS A/AAAA record at the VM and enable HTTPS (for example with Certbot). Once HTTPS is active, add `HTTPS_ENABLED=true` to `/etc/personal-digital-diary.env` and restart the service so the session cookie is marked secure. Do not send your passphrase over unencrypted public HTTP. Restrict public inbound rules to the ports you need.

## Persistence demonstration checklist

On the VM, create an account and open the public URL. Add three entries, then read one, edit one, and delete one. Reboot the VM with `sudo reboot`; after SSH reconnects, run `sudo systemctl status personal-digital-diary` and revisit the same URL. Remaining entries persist in `/var/lib/personal-digital-diary/personal_diary.db`. A reboot test was not performed from this local workspace because no cloud VM/provider access was supplied.

## Operational notes

- Database location: `DATABASE_PATH` environment variable; default is `personal_diary.db` beside the application.
- Back up the database file (and keep backups off the VM). A SQLite-aware backup tool or brief service pause is recommended for consistent copies.
- Logs: `sudo journalctl -u personal-digital-diary -f`
- Restart after code/config updates: `sudo systemctl restart personal-digital-diary`
- Run the built-in tests with `python -m unittest discover -s tests`.
