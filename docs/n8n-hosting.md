# n8n hosting on Lightsail (Paala Guard)

n8n runs in Docker on one Ubuntu Lightsail instance, behind Caddy, which gets HTTPS certificates from Let's Encrypt automatically.
Files: `infra/n8n/docker-compose.yml`, `infra/n8n/Caddyfile`, `infra/n8n/.env.example`.

n8n is pinned to `docker.n8n.io/n8nio/n8n:3.6.5`, the current stable version when this was written. Never use `latest`.

---

## 1. Lightsail instance (console)

1. **Lightsail → Create instance** → region **us-east-1** → Linux/Unix → **OS only: Ubuntu 24.04 LTS** → plan with **at least 2 GB RAM**.
2. **Networking → Create static IP** → attach it to the instance.
3. **Networking → IPv4 firewall**:

| Port | Source | Why |
|---|---|---|
| 22 TCP (SSH) | **your IP only** | admin |
| 80 TCP | anywhere | Let's Encrypt check + redirect to HTTPS |
| 443 TCP + 443 UDP | anywhere | HTTPS |

Never open 5678.
4. **DNS**: create an `A` record such as `n8n.<your-domain>` → the static IP. Without a domain you can use `<ip-with-dashes>.sslip.io`, for example `3-91-10-20.sslip.io`, but a real domain is more reliable.
5. Download the instance's SSH key (**Account → SSH keys**), e.g. `LightsailDefaultKey-us-east-1.pem`.

## 2. Connect and install Docker

From your laptop (Git Bash):
```bash
chmod 400 ~/Downloads/LightsailDefaultKey-us-east-1.pem
ssh -i ~/Downloads/LightsailDefaultKey-us-east-1.pem ubuntu@<STATIC_IP>
```

On the server (official Docker apt repository):
```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker ubuntu
exit                     # log out and SSH in again so the docker group applies
```
Check: `docker --version && docker compose version`

## 3. Copy the files and create .env

From your laptop, in the repo root:
```bash
ssh -i <key.pem> ubuntu@<STATIC_IP> "mkdir -p ~/n8n"
scp -i <key.pem> infra/n8n/docker-compose.yml infra/n8n/Caddyfile infra/n8n/.env.example ubuntu@<STATIC_IP>:~/n8n/
```

On the server:
```bash
cd ~/n8n
cp .env.example .env
sed -i "s/^N8N_ENCRYPTION_KEY=.*/N8N_ENCRYPTION_KEY=$(openssl rand -hex 32)/" .env
nano .env                # set N8N_DOMAIN and ACME_EMAIL
chmod 600 .env
grep N8N_ENCRYPTION_KEY .env   # copy this value into the team password manager NOW
```
**Back up `N8N_ENCRYPTION_KEY`.** If it is lost, every credential saved in n8n (the X-Internal-Key, the Telegram token and so on) becomes unreadable.

## 4. Start: create the owner first, then go public

The **first person to open a fresh n8n creates the owner account.** Create it before the public HTTPS site is up.

1. Start only n8n. It listens on `127.0.0.1:5678` on the server, so nobody else can reach it:
   ```bash
   cd ~/n8n && docker compose up -d n8n
   ```
2. In a **second** laptop terminal, open an SSH tunnel:
   ```bash
   ssh -i <key.pem> -L 5678:localhost:5678 ubuntu@<STATIC_IP>
   ```
3. Open **http://localhost:5678** in your browser and create the owner account (strong password, team email). Then **Settings → Personal → enable two-factor authentication**.
4. Back on the server, start Caddy for public HTTPS:
   ```bash
   docker compose up -d
   ```
5. Open **https://<N8N_DOMAIN>/** and sign in. The first certificate can take up to about a minute.

Invite teammates from **Settings → Users** (one account each, no shared passwords).

## 5. Everyday commands (on the server, in `~/n8n`)

```bash
docker compose ps                    # status
docker compose logs -f n8n           # n8n logs (Ctrl+C to stop following)
docker compose logs -f caddy         # certificate / proxy problems
docker compose restart n8n
docker compose down                  # stop (data stays in the volumes)
```

## 6. Back up and update n8n

1. Back up the data volume (holds the database, settings and encryption key file):
   ```bash
   cd ~/n8n
   docker compose stop n8n
   docker run --rm -v paalaguard-n8n_n8n_data:/data -v "$PWD":/backup alpine \
     tar czf /backup/n8n-data-$(date +%F).tgz -C /data .
   docker compose start n8n
   ```
2. Check the current stable version and its release notes. Do **not** jump to a new major version (e.g. 3 → 4) in hackathon week.
3. Change the tag in `docker-compose.yml`, here **and** in the repo:
   ```bash
   sed -i 's|n8nio/n8n:3.6.5|n8nio/n8n:<NEW_VERSION>|' docker-compose.yml
   docker compose pull n8n
   docker compose up -d n8n
   docker compose logs -f n8n
   ```
4. **Roll back:** put the old tag back, restore the `.tgz` into the volume, then run `docker compose up -d n8n`.

## 7. Export workflows to git (without credentials)

`export:workflow` writes workflow JSON only. Saved credential secrets are not included; a workflow refers to a credential only by name and id.

On the server:
```bash
cd ~/n8n
docker compose exec -u node n8n n8n export:workflow --all --separate --output=/home/node/.n8n/exports/
docker compose cp n8n:/home/node/.n8n/exports ./exports
ls ./exports
```
On the laptop:
```bash
scp -i <key.pem> "ubuntu@<STATIC_IP>:~/n8n/exports/*.json" n8n/workflows/
git diff n8n/workflows/     # check: no keys, tokens or chat_ids in the JSON
```
Before committing, search the files for anything secret: `grep -iE "key|token|secret|chat_id" n8n/workflows/*.json`. Anything sensitive belongs in an n8n credential, never in a node field.

---

## Security

- **Keep n8n updated.** Security fixes come in patch releases. Check the release notes at least weekly while the stack runs, and update with §6.
- **Never expose n8n without sign-in.** n8n always requires a user account. Create the owner through the SSH tunnel (§4) before Caddy goes public, turn on 2FA, and never publish port 5678. Only ports 80 and 443 (Caddy) and 22 (your IP only) are open.
- **Keep `.env` out of git.** The root `.gitignore` ignores `.env` and `.env.*` but keeps `.env.example`. Use `chmod 600 .env` on the server, and keep the encryption key in the password manager only.
- Store the X-Internal-Key (from Secrets Manager `paalaguard/internal`) as an n8n **Header Auth credential**, not as text inside a workflow.
- Protect n8n webhook trigger nodes that the trigger Lambda calls (WF2, WF3) with **Header Auth** too, so random callers cannot start a run.
- The `caddy_data` volume holds the certificates. Keep it, so you don't hit Let's Encrypt rate limits by re-issuing certificates.
- When the hackathon is over, export the workflows, then delete the instance and its static IP. An unattached static IP is charged.
