# tailnet-homelab

A private home lab dashboard that only exists on your [Tailscale](https://tailscale.com) network. No open ports, no public DNS, no login page: Tailscale decides who can reach it, gives it a real HTTPS certificate, and tells the API who each visitor is.

It's a small, working example of a pattern that's useful well beyond dashboards: **Tailscale + Caddy + an API in Docker Compose**, with identity-based admin access.

```mermaid
flowchart LR
    subgraph tailnet["Your tailnet (WireGuard)"]
        you["Laptop / phone<br/>signed in to Tailscale"]
    end

    subgraph host["Docker host (VM, server or laptop)"]
        subgraph ns["Shared network namespace"]
            ts["tailscale<br/>joins tailnet as 'homelab'"]
            caddy["caddy<br/>HTTPS via Tailscale cert"]
        end
        api["api × 2 replicas<br/>FastAPI"]
        proxy["socket-proxy<br/>read-only Docker API"]
        docker[("docker.sock")]
        site[/"site/ static HTML"/]
    end

    you -- "https://homelab.&lt;tailnet&gt;.ts.net" --> ts
    ts --- caddy
    caddy -- "/" --> site
    caddy -- "/api/* (round robin)" --> api
    api -- "whois: who is this IP?" --> ts
    api -- "container list, logs" --> proxy
    proxy -- "GET only" --> docker
```

## What you get

- **Status dashboard** (`/`): API health, disk use, container health, your devices and links.
- **Admin page** (`/admin.html`): tailnet peers, every container and its logs. Only for the tailnet logins you list in `.env`; everyone else gets "Access denied".
- **No passwords.** The API asks the local Tailscale daemon *who* is calling (`whois` on the caller's tailnet IP) and checks the login against `ADMINS`.
- **HTTPS with a real certificate** for `homelab.<your-tailnet>.ts.net`, issued through Tailscale. Nothing is exposed to the internet.
- **Least privilege for Docker.** The API never touches `docker.sock` directly: it goes through a read-only socket proxy on an internal network that only allows `GET` requests for containers and logs.
- **Zero-downtime API deploys.** `deploy.sh` starts new replicas, waits until they're healthy, then removes the old ones while Caddy load-balances.
- **Encrypted backups** of the two things Git doesn't hold (`.env` and Tailscale's state) with `backup.sh`, ready for a systemd timer.
- **CI** on every push: ruff, compose validation, Caddyfile parsing, image build and a smoke test. Pushes to `main` publish the API image to GitHub Container Registry.

## Quick start

You need Docker with Compose, and a Tailscale account with [MagicDNS and HTTPS certificates](https://tailscale.com/kb/1153/enabling-https) turned on.

1. **Clone it**
   ```bash
   git clone https://github.com/AtticusArquette/tailnet-homelab.git && cd tailnet-homelab
   ```
2. **Create an auth key** in the Tailscale admin console (Settings → Keys). A reusable, pre-approved key with a tag such as `tag:homelab` works well for servers.
3. **Fill in `.env`**
   ```bash
   cp .env.example .env && vim .env
   ```
   Set `TS_AUTHKEY`, your tailnet's hostname in `SITE_ADDRESS`, and your own login in `ADMINS`.
4. **Start it**
   ```bash
   docker compose up -d --build
   ```
5. **Open it** from any device on your tailnet: `https://homelab.<your-tailnet>.ts.net`. The first request can take a few seconds while the certificate is issued.

To find your exact login for `ADMINS`, open `/api/whoami` while signed in to Tailscale.

## How it works

| Piece | Job |
|---|---|
| `tailscale` | Joins your tailnet with the hostname in `TS_HOSTNAME` and owns the network namespace. Its state lives in the `ts_state` volume, so the node keeps its identity across restarts. |
| `caddy` | Runs inside the tailscale container's network (`network_mode: service:tailscale`), so it listens on the tailnet IP. Gets its certificate from tailscaled through the shared socket volume. Serves `site/` and load-balances `/api/*` across the API replicas. |
| `api` | FastAPI on the `homelab` bridge network. Every route lives under `/api/`. Reads the tailscaled socket for `whois` and peer lists. |
| `socket-proxy` | Exposes a read-only slice of the Docker API (containers and logs, no `POST`) on an internal network with no internet access. |

### API

| Route | Who | What |
|---|---|---|
| `GET /api/health` | anyone on the tailnet | liveness (used by CI and the healthcheck) |
| `GET /api/status`, `/api/disk` | anyone on the tailnet | host, uptime and disk use |
| `GET /api/health/containers` | anyone on the tailnet | counts only, no names |
| `GET /api/whoami` | anyone on the tailnet | your tailnet login, device and admin flag |
| `GET /api/admin/overview`, `/peers`, `/containers`, `/containers/{name}/logs` | `ADMINS` only | the admin page's data |
| `GET /api/docs` | anyone on the tailnet | interactive API docs |

Outside the stack (running uvicorn locally, or in CI) there's no tailscaled socket: `whoami` reports `known: false` and admin routes return 403. That's expected.

## Configuration (`.env`)

| Variable | Example | Purpose |
|---|---|---|
| `TS_AUTHKEY` | `tskey-auth-…` | Tailscale auth key. Only needed for the first start; after that the node identity lives in `ts_state`. |
| `TS_HOSTNAME` | `homelab` | The machine name on your tailnet. |
| `SITE_ADDRESS` | `homelab.tail1234.ts.net` | Full tailnet hostname Caddy serves (must match `TS_HOSTNAME`). |
| `ADMINS` | `you@github` | Comma-separated tailnet logins allowed into the admin pages. |
| `COMPOSE_PROJECT_NAME` | `homelab` | Lets you run a second copy (e.g. `homelab-dev` with its own `TS_HOSTNAME`) on the same machine. |

## Day-to-day

```bash
docker compose up -d --build api     # rebuild the API after changing app.py
./deploy.sh                          # zero-downtime API deploy (build locally)
./deploy.sh --pull                   # same, using the image CI published
BACKUP_KEY=<fingerprint> ./backup.sh # encrypted backup of .env + Tailscale state
```

After changing `.env`, run `docker compose up -d --force-recreate`. Whenever `tailscale` is recreated, `caddy` must be recreated too, because it shares tailscale's network namespace.

`infra/vm/` has notes for running this on a Hyper-V VM, including a chrony config that keeps the clock right after the VM is paused or restored (TLS and Tailscale both care about the clock).

## Security notes

- Nothing listens on a public interface. Access is whatever your [Tailscale ACLs](https://tailscale.com/kb/1018/acls) allow; consider restricting the `tag:homelab` node to the people who should see it.
- `.env` holds a live auth key: it's gitignored, and `backup.sh` only ever stores it encrypted.
- Admin identity comes from tailscaled, not from anything the browser sends.

See [SECURITY.md](SECURITY.md) to report a problem.

## Licence

[MIT](LICENSE)
