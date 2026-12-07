# JB Student Village

## Local setup

Use Python 3.11 or newer. From this folder, install the backend packages:

```powershell
py -m pip install -r requirements.txt
```

The first local run creates `instance/development-data.key` and an SQLite database in `instance/`. These are local development files and are intentionally excluded from source control. The development encryption key is stored beside the database, so this mode is for local evaluation only.

Manager signup no longer uses a shared registration code. To preserve applicant privacy, manager accounts can only be created using email addresses explicitly authorized by the administrator. Add Katekani's actual manager email (and any other approved manager emails) to the server environment before starting the site:

```powershell
$env:JB_MANAGER_EMAILS = "manager@example.com"
py app.py serve
```

Multiple approved manager emails can be comma-separated. An administrator can also provision a manager directly from a private terminal without requiring the email allowlist:

```powershell
py app.py create-manager manager@example.com
```

Open <http://127.0.0.1:8000>. Applicants and managers use the same login form; the server determines each account's role. A manager can control open/closed state, capacity, and an applicant notice separately for each year from 2027 through 2035. When an intake is closed or reaches capacity, new applications are rejected by the server and the applicant sees the manager's notice or a clear default message. Managers can set applications to Submitted, Under review, Waiting list, Application approved, or Declined, leave feedback, and permanently delete an application. Deletion removes the application from the applicant portal and frees its intake capacity.

When SMTP is configured, saving a changed status or feedback sends an email notification to the applicant's account email. Feedback is always saved to the applicant portal, even if email is unavailable. Configure an SMTP provider using environment variables; never commit SMTP credentials. Re-start the server after changing these settings:

```powershell
$env:JB_SMTP_HOST = "smtp.example.com"
$env:JB_SMTP_PORT = "587"
$env:JB_SMTP_USERNAME = "smtp-user"
$env:JB_SMTP_PASSWORD = "provider-password"
$env:JB_SMTP_SENDER = "JB Student Village <applications@example.com>"
$env:JB_SMTP_STARTTLS = "1"
py app.py serve
```

Use the sender address authorized by your email provider. For implicit TLS on port 465, set `JB_SMTP_USE_SSL=1` and `JB_SMTP_STARTTLS=0`. The manager portal reports whether an update email was sent, failed, or could not be attempted because SMTP is not configured.

Applications, account names, email addresses, and application details are encrypted in SQLite. Passwords are stored as PBKDF2-SHA256 hashes, and session tokens are random, HttpOnly cookies backed by the database.

## Deployment and applicant privacy

Do not expose the Waitress development deployment directly to the public internet. Deploy behind a maintained HTTPS reverse proxy or managed platform, use a persistent private database volume, and set `JB_ENV=production`, `JB_COOKIE_SECURE=1`, and `JB_DATA_KEY` from the hosting provider's secret manager. Generate a Fernet key with:

```powershell
py -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep the encryption key separate from the database, never commit it, and back it up securely. The encryption key must remain stable: losing it makes encrypted account and application data unreadable. Secure the database volume and backups, restrict manager account provisioning, configure HTTPS and domain access, and publish an appropriate privacy notice/retention policy before collecting real applicants' information. Keep Python packages patched and monitor the hosting environment. SQLite is suitable for a small residence intake; use managed PostgreSQL if concurrent traffic or operational requirements grow.

For a container platform, also bind to the platform interface and assigned port (for example `JB_HOST=0.0.0.0` and `JB_PORT` set to the platform's port variable); terminate TLS at the platform or reverse proxy. Provision the manager only after the production database and encryption key are configured.

## Tests

```powershell
py -m unittest discover -s tests -v
```
