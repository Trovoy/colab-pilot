# Private access and Linux deployment

## Boundaries

The default provider is disabled. The colab provider only reads Google inventory. The optional operator CLI requires an independently established, authorized SSH endpoint with an already verified host key. No Colab SSH proxy is invoked. The pinned CLI's proxy resolver can auto-create a session when a name is missing. No runtime provisioning, remote SSH installation or Playground takeover is implemented here.

### SSH from Windows

Use a dedicated identity with a private ACL and a separate known_hosts file obtained through a trusted channel. Verify the host fingerprint independently. The utility runs the installed OpenSSH client in the foreground with no inherited SSH configuration, no agent, no password prompt and strict host checking. Both endpoints of each forward use IPv4 loopback. Exit the process to close the forward. Do not share these ports through a public listener. Private forwarding does not add application authentication.

From the project root with Python dependencies installed, substitute real paths for the examples below. The pilot action targets the backend on the VPS at the default port 18765. It does not serve a frontend bundle.

```powershell
.\.venv\Scripts\python backend/private_access.py pilot --host vps.example.invalid --user operator --identity C:\private\pilot.key --known-hosts C:\private\pilot_hosts --local-port 18765
```

Other actions are comfyui (8188), llama_cpp (8080) and jupyter (8888). The destination is always loopback on the specified SSH host. A VPS is not a Colab runtime. Application actions require that the service already exists on that host or is independently forwarded there through a permitted private connection. No model API, Jupyter server or SSH server is published by Compose. The CLI never accepts arbitrary forwarding destinations from HTTP requests. Use only where permitted by Colab terms.

### Runtime telemetry

The metrics command sends backend/runtime_probe.py to python3 -I - on the named SSH endpoint. It executes a read-only sampler there. Use it only on a runtime you control. CPU and memory reflect Linux /proc. Disk reflects /content or the root filesystem. GPU fields use nvidia-smi for a single visible GPU. Unavailable or ambiguous values stay null. This sample cannot determine region, account, runtime ownership, billing or remaining lifetime.

Without publication flags the CLI prints one snapshot. To supply snapshots to the API, explicitly bind the correct endpoint to its 32-character Pilot session ID from GET /api/v1/sessions. The operator is responsible for confirming that association. Use a dedicated directory writable only by the publisher. The server must see it read-only. Run the publisher as the same numeric UID as the backend (10001 for the default Docker image), or configure equivalent private filesystem permissions. Published files have owner-only access on Linux. Never mount a private SSH key into the API container.

```sh
python backend/private_access.py metrics --host runtime.example.invalid --user operator --identity /private/runtime.key --known-hosts /private/verified_hosts --session-id SESSION_ID --publish-dir ./probes
```

Use a fresh sample every 15–30 seconds while required. No recurring job is installed. Each SSH invocation rechecks the host key. Set PILOT_PROBE_DIR to the absolute directory for host execution or add deploy/telemetry.yml to Compose. The backend uses the latest complete sample only for a matching Google inventory session. Samples older than 60 seconds, more than five seconds in the future, malformed or oversized are ignored. No ownership, billing or lifecycle decision is based on these readings. The browser cannot select an SSH host. Keep clocks synchronized and stop collecting on endpoint reassignment. This feature is opt-in.

## First-install checks

Use a dedicated directory and project name. Keep .env owner-readable only. Read [integration settings](integrations.md) for secret handling. To generate `.env` and `secrets/colab.key` without overwriting existing files or printing secrets, run:

```sh
python3 deploy/bootstrap.py --provider colab --origin https://pilot.example.invalid
```

Add `--telegram-user-id <id>` (and place the bot token in `secrets/telegram.key` with `chmod 600`) or `--telemetry` as needed. For a new Linux host run `python3 deploy/preflight.py` from the project root before starting anything. Add --integrations when using the file secrets override and --telemetry when mounting ./probes. Use --config-only for an offline Compose configuration check. The script consumes expanded Compose JSON privately and reports errors without echoing secrets. It checks binding, environment and container restrictions. The full check additionally requires local Docker, checks for a conflicting Compose project and volume, and attempts a temporary loopback bind. It does not change existing services, verify DNS, confirm bind-mount permissions inside the container or guarantee that ports will remain free. Never use this first-install check to decide that an existing volume can be removed.

Example for a full production stack (backend + secrets mount + bundled Nginx Web UI). For guided or automated installation (including automatic UID/GID `10001` permission handling and `COMPOSE_FILE`), prefer `./deploy/install.sh` or [AI one-click deployment](ai-deploy.md). Manual steps:

```sh
python3 deploy/bootstrap.py --provider colab --origin https://pilot.example.invalid --web
# Allow container UID/GID 10001 read-only access without world permissions
sudo chown -R "$(id -u):10001" secrets && chmod 750 secrets && chmod 640 secrets/*.key
python3 deploy/preflight.py --integrations --web
docker compose up -d --build
docker compose ps
```

Add `-f deploy/telemetry.yml` (and `--telemetry` to bootstrap/preflight) only if you also use opt-in SSH metrics sampling. Because `bootstrap.py` writes `COMPOSE_FILE` into `.env`, subsequent `docker compose` commands automatically include all configured files. The backend listens on `127.0.0.1:${PILOT_PORT:-18765}` and the Web UI Nginx container listens on `127.0.0.1:${PILOT_WEB_PORT:-18766}` (proxying `/api/v1` and `/api/v1/ws` to the backend).

Do not remove volumes during rollback. Verify authenticated health and provider mode, then rehearse backup and restore in a separate directory. Preserve the encryption key separately.

## Automated daily backups

`deploy/backup-daily.sh` automatically detects its repository root (overridable via `PILOT_ROOT`), copies `/data/colab.sqlite` (or `PILOT_DB_NAME`) using Python's SQLite online backup API (`backend/backup.py`) and verifies snapshot integrity without stopping the container. Backups exclude `.env` and `secrets/colab.key`, which must be backed up separately.

Example crontab entry (runs daily at 04:00 in host local time; adjust paths to match your deployment directory):

```cron
0 4 * * * /path/to/colab-pilot/deploy/backup-daily.sh >> /path/to/colab-pilot/backups/cron.log 2>&1
```

To rehearse recovery, restore a snapshot to a separate directory with `python3 backend/backup.py <snapshot> <restored>/colab.sqlite` and start an isolated instance with `PILOT_DATA_DIR` pointing at `<restored>`. Never point two processes at the same SQLite database.

## HTTPS

HTTPS is required in production so the browser can use HttpOnly `Secure` session cookies, exact-origin WebSocket checks, and WebAuthn Passkeys. Set `PILOT_ORIGIN` in `.env` to the exact `https://...` origin serving the UI.

### Option A: Caddy (simplest automatic Let's Encrypt HTTPS)

See `deploy/Caddyfile.example`:

```caddyfile
pilot.example.com {
    reverse_proxy 127.0.0.1:18766
}
```

Caddy automatically obtains and renews TLS certificates and proxies both HTTP and WebSocket connections.

### Option B: Cloudflare Tunnel (no open inbound ports required)

Using Cloudflare Tunnel avoids opening public inbound HTTP/HTTPS ports on the VPS firewall:

1. Create a tunnel in Cloudflare Zero Trust and configure a public hostname (for example `pilot.example.com`) pointing to `http://127.0.0.1:18766` (the `deploy/web.yml` Nginx container).
2. Install `cloudflared` on the VPS and register it as a `systemd` service (`cloudflared.service`) using the tunnel token or credentials file kept outside this repository with `chmod 600`.
3. Optionally place a Cloudflare Access policy in front of the hostname for an additional authentication layer.
4. Set `PILOT_ORIGIN=https://pilot.example.com` in `.env` and restart the Compose stack.

### Option C: Nginx with TLS / mutual TLS

`deploy/nginx.conf.example` is an optional site for an existing Nginx `http` context using mutual TLS for the entire site, including static assets. The API still requires the operator bearer/cookie and WebSocket authentication frame. Replace the hostname, certificate paths, client trust anchor and built frontend path (or proxy to `127.0.0.1:18766`). Ensure the dedicated client CA only authorizes intended operators. Use the host's normal MIME mappings, set `PILOT_ORIGIN` to the exact HTTPS origin and adjust the upstream if `PILOT_PORT` differs. Check existing listeners and virtual hosts before installation. Never overwrite a global server configuration. No changes to system Nginx are performed by this project.

Run python3 deploy/check_proxy.py on Linux with openssl and nginx installed to check the template using temporary certificates and loopback ports. This runs a test upstream, not the production API. Test the actual host configuration separately before any reload.
