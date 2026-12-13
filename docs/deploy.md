# Deployment

You can run `polyglav serve` directly, but a fleet of agents is best supervised by Docker: one container per agent, restarted on failure, with config and sessions on a mounted folder. Polyglav has two install paths:

- **Single interactive agent** - install with pipx and run the REPL, `polyglav run`, or `polyglav serve` by hand. See [INSTALL.md](../INSTALL.md).
- **Supervised fleet or always-on server** - this page. Build the image from the repo's `Dockerfile` and run one container per agent with `docker-compose.yml.example`.

The Docker templates live at the repo root (`Dockerfile`, `polyglav-entrypoint.sh`, `docker-compose.yml.example`) and work as-is. Per-agent values (the project path, the port, the API key, and the API token) are configured on your machine, never in the templates. A deployed agent is always `polyglav serve` pointed at a folder inside the container. The folder holds `.polyglav/config.json` (provider, model, system prompt, tool permissions, plugins) and writes sessions under `.polyglav/sessions/`. Mount that folder into the container and the agent keeps its state across restarts.

**The API has no authentication of its own beyond a bearer token, and that token is the only thing between a reachable port and code execution in the container.** Set `POLYGLAV_TOKEN`, publish the port on `127.0.0.1` (the `-p 127.0.0.1:8781:8781` form, never a bare `-p 8781:8781`), and let a reverse proxy add anything more. A non-loopback bind without a token refuses to start.

## Docker

The image runs `polyglav serve` and takes five environment variables:

| Variable | Default | Purpose |
|----------|---------|---------|
| `POLYGLAV_HOST` | `0.0.0.0` | Bind address inside the container |
| `POLYGLAV_PORT` | `8787` | Bind port |
| `POLYGLAV_PATH` | (unset) | Project path the agent is scoped to. When set, the server uses `--path` and reads `.polyglav/config.json` from that directory |
| `POLYGLAV_TOKEN` | (unset) | Bearer token required on every route except `/health`. Required for the `0.0.0.0` bind the image uses |
| `POLYGLAV_ALLOW_UNAUTHENTICATED` | (unset) | Skip the token requirement for a container published on loopback only. Documented escape hatch, not a default |

Build the image from the repo root:

```bash
docker build -t polyglav .
```

### Single agent

```bash
docker run -d --name docs-agent -p 127.0.0.1:8781:8781 \
  -e POLYGLAV_PORT=8781 \
  -e POLYGLAV_PATH=/srv/docs \
  -e POLYGLAV_TOKEN="$(openssl rand -hex 16)" \
  -v "$PWD/agents/docs:/srv/docs" \
  polyglav
```

The mounted `agents/docs` directory holds the agent's `.polyglav/config.json` (model and permissions) and its sessions. The API key resolves from the global provider registry (`~/.config/polyglav/providers.json`), so mount that file into the container (or register the connection with `/connect` inside it) for keyed providers. The container runs as root, so agent-written session files are root-owned on the host. Add `--user "$(id -u):$(id -g)"` if you want them owned by your uid.

### Fleet with Docker Compose

The repo root's `docker-compose.yml.example` defines one service per agent. Copy it to `docker-compose.yml` and adjust the services (name, `POLYGLAV_PATH`, port, and volume, since the API key and model come from the mounted `.polyglav/config.json`):

```yaml
services:
  docs-agent:
    build:
      context: .
    environment:
      POLYGLAV_PORT: 8781
      POLYGLAV_PATH: /srv/docs
      POLYGLAV_TOKEN: ${POLYGLAV_TOKEN:?set POLYGLAV_TOKEN before starting the fleet}
    volumes:
      - ./agents/docs:/srv/docs
    ports:
      - "127.0.0.1:8781:8781"
    restart: unless-stopped
```

Export the token before `docker compose up`, so Compose substitutes it and both services share one credential:

```bash
export POLYGLAV_TOKEN="$(openssl rand -hex 16)"
```

Ports publish on `127.0.0.1` so the JSON API stays host-local behind your reverse proxy, which is also where any stronger authentication belongs. Containers run as root. Add `user: "1000:1000"` (your uid) to a service if you want agent-written files in the mounted folders owned by you. Add an agent by copying a service block and changing the name, port, volume, and token. Bring the fleet up:

```bash
docker compose up -d
```

Compose's `restart: unless-stopped` restarts a dead agent. See [docs/usage/programming.md](usage/programming.md) for a full role-based programming fleet built on this template.

## Static site on a VPS

`site/install.sh` provisions the static landing page on a fresh Debian or Ubuntu server. It installs nginx, certbot, and ufw, clones the repository into `/var/www/polyglav`, serves `site/`, issues a Let's Encrypt certificate, redirects HTTP to HTTPS, and opens ports 22, 80, and 443. The script is idempotent, so a second run updates the checkout and keeps an existing certificate.

Configuration comes from the environment, so no domain or contact address is stored in the repository:

| Variable | Required | Purpose |
|----------|----------|---------|
| `POLYGLAV_DOMAIN` | yes | Hostname for the nginx server block and the certificate |
| `POLYGLAV_EMAIL` | no | Let's Encrypt contact address. When unset, certbot registers without one |

```bash
POLYGLAV_DOMAIN=example.com POLYGLAV_EMAIL=you@example.com sh site/install.sh
```

The same call works over the network, with `sudo` when the login user is not root:

```bash
curl -fsSL https://raw.githubusercontent.com/polyglav/polyglav/refs/heads/main/site/install.sh \
  | sudo env POLYGLAV_DOMAIN=example.com sh
```

Point the domain's DNS at the host before running the script, since the certificate challenge resolves over the public address. The script never enables ufw, so it cannot lock out an SSH session on a host where the firewall is still inactive. A renewal dry run finishes the run.

## Health checks

Every deployed agent exposes `GET /health`, which returns `{"status": "ok"}`. For an external monitor, poll the health endpoint on each agent's port:

```bash
curl -fsS localhost:8781/health
```
