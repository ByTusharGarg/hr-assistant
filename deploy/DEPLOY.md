# Option 1 Deployment Guide ($0 / Month Resume Stack)

Deploy **Horilla HRMS**, **`horilla-mcp`**, **`hr-assistant` backend (pgvector RAG)**, and **PostgreSQL + pgvector** on a single **Oracle Cloud Always Free ARM64 VM**, with **Vercel** hosting the Next.js frontend and **Google Gemini / Groq free tiers** powering RAG + chat.

## 1. Provision the Oracle Cloud Always Free VM ($0/mo)

1. Create an Oracle Cloud Infrastructure (OCI) account and launch a Compute Instance in your Home Region:
   - **Image:** Ubuntu 24.04 Minimal aarch64 (ARM64)
   - **Shape:** `VM.Standard.A1.Flex` — **2 OCPUs, 12 GB RAM** (Always Free eligible)
   - **SSH Key:** Upload your public key (`~/.ssh/id_ed25519.pub`)
2. In your VCN **Security List** → **Ingress Rules**, allow TCP ports **22**, **80**, and **443** from `0.0.0.0/0`.
3. SSH into the VM and run the bootstrap script:
   ```bash
   ssh ubuntu@<VM_PUBLIC_IP>
   curl -fsSL https://raw.githubusercontent.com/ByTusharGarg/hr-assistant/main/deploy/bootstrap-vm.sh | bash
   # Log out and back in so docker group permissions apply
   ```
4. Copy `deploy/` files (`docker-compose.yml`, `Caddyfile`, `init-db.sql`, `.env.prod.example`) into `/opt/hr-assistant/`, create `/opt/hr-assistant/.env.prod`, and fill in:
   - `API_DOMAIN=api.<VM_PUBLIC_IP_WITH_DASHES>.sslip.io` (e.g. `api.203-0-113-10.sslip.io`)
   - `CORS_ORIGINS=https://<your-vercel-project>.vercel.app`
   - Generated secrets (`POSTGRES_PASSWORD`, `HORILLA_SECRET_KEY`, `HORILLA_DB_INIT_PASSWORD`, `MCP_AUTH_TOKEN`, `SESSION_SECRET`)
   - Free API keys (`GEMINI_API_KEY`, optional `GROQ_API_KEY`)
5. Start the stack and load demo data once:
   ```bash
   cd /opt/hr-assistant
   docker compose --env-file .env.prod up -d
   docker compose --env-file .env.prod exec horilla python manage.py load_demo_data --no-input
   docker compose --env-file .env.prod exec horilla python manage.py shell -c \
     "from django.contrib.auth import get_user_model as g; [(u.set_password('Horilla@Demo1'), u.save()) for u in g().objects.filter(username__in=['admin','michael.brown@horilla.com','emily.clark@horilla.com','christopher.miller@horilla.com','emma.lee@horilla.com'])]"
   ```

## 2. Deploy the Frontend on Vercel ($0/mo)

1. Import `ByTusharGarg/hr-assistant` in Vercel with **Root Directory = `frontend`**.
2. Add Environment Variable:
   - `NEXT_PUBLIC_API_URL=https://api.<VM_PUBLIC_IP_WITH_DASHES>.sslip.io`
3. Deploy and verify `CORS_ORIGINS` on the VM matches the Vercel URL.

## 3. Enable CI/CD in GitHub

### `hr-assistant` Repository Secrets (`Settings -> Secrets and variables -> Actions`)
| Secret | Purpose |
|---|---|
| `VM_HOST` | Public IP of the Oracle Cloud VM |
| `VM_USER` | SSH user (e.g. `ubuntu`) |
| `VM_SSH_KEY` | Private SSH key matching the VM's authorized key |
| `API_DOMAIN` | e.g. `api.203-0-113-10.sslip.io` (used for post-deploy health check) |
| `VERCEL_TOKEN` | Vercel personal token (for CD frontend deploys) |
| `VERCEL_ORG_ID` | From `vercel/.vercel/project.json` |
| `VERCEL_PROJECT_ID` | From `vercel/.vercel/project.json` |

### `horilla-mcp` Repository Secrets
| Secret | Purpose |
|---|---|
| `VM_HOST` | Public IP of the Oracle Cloud VM |
| `VM_USER` | SSH user (e.g. `ubuntu`) |
| `VM_SSH_KEY` | Private SSH key matching the VM's authorized key |

> **Package visibility:** Ensure `ghcr.io/bytushargarg/hr-assistant-backend` and `ghcr.io/bytushargarg/horilla-mcp` packages are set to **Public** in GitHub Packages (or run `docker login ghcr.io` once on the VM).
