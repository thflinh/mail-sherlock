# Deployment Guide

Production: **https://mailsherlock.space**

## How it runs

```
              Browser
                 │ HTTPS
                 ▼
              Cloudflare (proxy, SSL mode: Full (strict))
                 │ HTTPS
                 ▼
              AWS Lightsail (2 GB, Ubuntu 24.04, static IP)
              ┌─────────────────────────────┐
              │  nginx (port 80/443)        │  ← Let's Encrypt cert (certbot)
              │    ↓                        │
              │  Docker: FastAPI backend    │  ← port 8000, only reachable from the server itself
              │  + serves the React page    │
              └────────┬────────────────────┘
                       │
              MongoDB Atlas   +   Anthropic Claude
```

GitHub builds the app on every push to `main`, and the server downloads and starts it. The code is never copied to the server or built there. [CICD.md](CICD.md) describes this part.

**Cost:** $12 a month for the server, with the address and a 60 GB disk included. The Atlas database is free. Claude is paid by use.

**Size:** 2 GB of memory is the minimum, because the search model and PyTorch need about 800 MB. The app also has to run as one process that is always on, since it checks for new mail every 10 minutes.

---

## Set up a new server

Commands on your PC are for **Git Bash** on Windows. Check the prompt before you run anything:
- `<you>@<pc> MINGW64` → your PC
- `ubuntu@ip-...` → the server

`<STATIC-IP>` is the server's fixed public address from Step 2. `<KEY>` is the name of your key file.

### Step 1: Create the server (Lightsail)

[lightsail.aws.amazon.com](https://lightsail.aws.amazon.com) → **Create instance**:
- **Region:** the same one as the database, or close to it
- **Image:** Linux operating system → **Ubuntu 24.04 LTS**
- **Plan:** General purpose, Dual-stack, **2 GB ($12)**. The smaller plans run out of memory.
- **Name:** `mail-sherlock`. You can't change it later.
- **Advanced settings → SSH key:** create a new one and save it in `~/.ssh/`, never in the project folder.

Leave automatic snapshots off. They cost extra, and all user data is in Atlas.

### Step 2: Fixed address and firewall (Lightsail)

On the server's **Networking** tab:
1. **Attach static IP.** It's free while it is attached. Use the **public** address, not the private one that starts with `172.`.
2. The firewall needs these rules:

| Application | Port | Why |
|---|---|---|
| SSH | 22 | Open to everyone, because GitHub connects from changing addresses. Only the key can log in. |
| HTTP | 80 | Needed for the certificate |
| HTTPS | 443 | The site. Add this rule yourself. |

### Step 3: Install the software (server)

```bash
ssh -i ~/.ssh/<KEY> ubuntu@<STATIC-IP>
```

Add 2 GB of swap, in case memory runs short:
```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

Install Docker, nginx, and certbot, then restart:
```bash
sudo apt update && sudo DEBIAN_FRONTEND=noninteractive apt upgrade -y
sudo apt install -y docker.io nginx certbot python3-certbot-nginx
sudo systemctl enable --now docker
sudo usermod -aG docker ubuntu
sudo reboot
```

Wait about 30 seconds, log in again, and check:
```bash
docker ps    # an empty table, no "permission denied"
free -h      # Swap: 2.0Gi
```

### Step 4: Database (MongoDB Atlas)

1. Create a free cluster (**M0**) on AWS, in the server's region.
2. Create a database user with read and write access. Use a long password with only letters and numbers, because symbols can break the connection link.
3. **Network Access → Add IP Address** → `<STATIC-IP>`. Leave the temporary switch off, and don't allow `0.0.0.0/0`.
4. **Connect → Drivers** → copy the link that starts with `mongodb+srv://`, and put the password in it.

Atlas pauses a free cluster after 30 days without connections. **Resume** wakes it up.

### Step 5: Settings file (server)

```bash
mkdir -p ~/mail-sherlock
touch ~/mail-sherlock/.env
chmod 600 ~/mail-sherlock/.env
nano ~/mail-sherlock/.env
```

```env
MONGODB_URI=mongodb+srv://<user>:<password>@<cluster>.mongodb.net/?retryWrites=true&w=majority
DB_MAIL=mail_sherlock
ANTHROPIC_API_KEY=...
HF_TOKEN=...
GOOGLE_CREDENTIALS_JSON={"web":{...}}
BACKEND_URL=https://mailsherlock.space
```

- **No quotes around the values.** Docker would pass them on as part of the value.
- **`BACKEND_URL`** has to be the public HTTPS address. Google sends users back to `BACKEND_URL` + `/auth/callback`, and `https://` makes the sign-in cookies `Secure`.
- **`GOOGLE_CREDENTIALS_JSON`** is the whole OAuth client file on one line.
- Leave `ALLOW_SEED` out. It's only for local tests.

Check it, without showing the values:
```bash
cd ~/mail-sherlock
sed -i 's/\r$//' .env          # remove Windows line endings
cut -d= -f1 .env               # the 6 names above
grep -cE '=["'\'']' .env        # 0 (no quoted values)
grep '^GOOGLE_CREDENTIALS_JSON=' .env | cut -d= -f2- | python3 -m json.tool > /dev/null && echo JSON OK
```

### Step 6: nginx

From the project folder on your PC. [nginx.conf](nginx.conf) turns off buffering, so replies appear while they are written:
```bash
scp -i ~/.ssh/<KEY> nginx.conf ubuntu@<STATIC-IP>:/tmp/mail-sherlock.conf
```

On the server:
```bash
sudo sed 's/server_name _;/server_name mailsherlock.space;/' /tmp/mail-sherlock.conf | sudo tee /etc/nginx/sites-available/mail-sherlock > /dev/null
sudo ln -s /etc/nginx/sites-available/mail-sherlock /etc/nginx/sites-enabled/
sudo rm /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

### Step 7: Point the domain at the server (Cloudflare)

`mailsherlock.space` → **DNS → Records**:
- **A** record `mailsherlock.space` → `<STATIC-IP>`, with the proxy off (**DNS only**, grey cloud).
- Delete all other A and AAAA records for the main domain.

It has to be grey for now. With the orange cloud, Cloudflare sends HTTP visitors to HTTPS before they reach the server, and the certificate check in the next step fails.

Check from your PC:
```bash
nslookup mailsherlock.space 1.1.1.1    # only <STATIC-IP>; 104.21.x or 172.67.x means the proxy is still on
curl -I http://mailsherlock.space      # "Server: nginx"; 502 is right until the app runs
```

### Step 8: HTTPS certificate (server)

```bash
sudo certbot --nginx -d mailsherlock.space --redirect --agree-tos --register-unsafely-without-email -n
sudo certbot renew --dry-run    # "all simulated renewals succeeded"
```

It renews by itself.

### Step 9: Turn the Cloudflare proxy on

1. **SSL/TLS → Overview** → **Full (strict)**.
2. **DNS** → the A record → **Proxied** (orange cloud).

### Step 10: Google sign-in

Google Cloud Console → **APIs & Services → Credentials** → your OAuth client → **Authorized redirect URIs** needs:
```
https://mailsherlock.space/auth/callback
```
Keep `http://localhost:8000/auth/callback` for your PC. Only the people under [Test users](#step-3-add-test-users) can sign in.

### Step 11: Let GitHub deploy

Sign in to GitHub as the repo's owner. Open **Settings → Environments → ec2-production** and set these secrets. The names are from the first server, which was on EC2:

| Secret | Value |
|---|---|
| `EC2_HOST` | `<STATIC-IP>` |
| `EC2_USER` | `ubuntu` |
| `EC2_SSH_KEY` | everything in the key file, with the `BEGIN` and `END` lines |

### Step 12: First release

Push to `main`, or run the last run again under **Actions**. Then check:

- [ ] `https://mailsherlock.space/health` says `"database":"up"`
- [ ] `https://mailsherlock.space` shows the page
- [ ] You can connect Gmail, and your mail appears
- [ ] A question gets an answer

### Step 13: Get an email when the site goes down

Let a free uptime service, like UptimeRobot, open `https://mailsherlock.space/health` every few minutes and email you when it fails. This address also checks the database.

---

## Changing things later

- **New version:** push to `main`. The site is away for about a minute while the new version starts. If it doesn't start, the previous version comes back. See [CICD.md](CICD.md).
- **Settings file:** edit `~/mail-sherlock/.env` on the server, then run the last **Deploy** job again under **Actions**. `docker restart` is not enough, because it keeps the old settings.
- **nginx:** edit `/etc/nginx/sites-available/mail-sherlock`, then `sudo nginx -t && sudo systemctl reload nginx`.
- **Logs:** `docker logs --tail 100 mail-sherlock`. They can have text from real mail, so don't share them.

---

## Troubleshooting

| Problem | Cause | Fix |
|---|---|---|
| Cloudflare error 522 | The server can't be reached | Is it running? Is the A record the static IP? Are ports 80 and 443 open? |
| Error 502 | nginx runs, but the app doesn't | `docker ps -a`, then `docker logs --tail 100 mail-sherlock` |
| The deploy job says `i/o timeout` | GitHub can't reach the server | Check `EC2_HOST` and port 22 |
| The deploy job says "The new version didn't start" | See the log | `docker logs mail-sherlock-failed` on the server |
| The log has a MongoDB timeout | Atlas blocks the server, or the cluster is paused | Step 4 |
| Google says `redirect_uri_mismatch` | The address is missing, or `BACKEND_URL` is wrong | Steps 10 and 5 |
| `curl http://mailsherlock.space` shows `Server: cloudflare` | The Cloudflare proxy is still on | Step 7 |
| `docker ps` says `dockerDesktopLinuxEngine` | You ran it on your PC | Log in to the server first |

---

## Databases used before December 26, 2026

Skip this with a new database. Both scripts **permanently delete** what they can't match, so start with the dry run, which only counts.

**Used before December 24:** users were browsers then, and now they are Google accounts. This moves chats, events, and mail to the right account. Everyone has to sign in with Google again.
```bash
docker exec -w /app/backend mail-sherlock python -m scripts.migrate_accounts --dry-run
docker exec -w /app/backend mail-sherlock python -m scripts.migrate_accounts
```

**Used before December 26:** users had up to 20 chats, and now they have one. This keeps the last 14 days of each user's newest chat and deletes the others. Run it second.
```bash
docker exec -w /app/backend mail-sherlock python -m scripts.keep_newest_chat --dry-run
docker exec -w /app/backend mail-sherlock python -m scripts.keep_newest_chat
```

---

## Google OAuth — Option 2: Test Users (up to 100, no verification needed)

Instead of going through Google's 1–4 week OAuth verification process, keep the app in **Testing** mode and manually add allowed users. Test users get the full normal login experience with no warning screens.

### Step 1: Go to Google Cloud Console

1. Go to [console.cloud.google.com](https://console.cloud.google.com)
2. Make sure you are in the **correct project** — the one where your `credentials.json` was created

### Step 2: Configure OAuth Consent Screen

1. Left sidebar → **APIs & Services** → **OAuth consent screen**
2. Fill in if not already set:
   - **App name**: `Mail Sherlock`
   - **User support email**: your Gmail
   - **Developer contact email**: your Gmail
3. Save and continue through all steps. Under **Data access** (or **Scopes**), add `gmail.readonly`, `gmail.compose`, and `calendar.events.owned`. For the last one, first open **APIs & Services** → **Library** and enable the **Google Calendar API**
4. Make sure **Publishing status** is set to **Testing** (not "In production")

### Step 3: Add Test Users

1. On the OAuth consent screen page, scroll to **Test users**
2. Click **+ Add Users**
3. Enter Gmail addresses (up to 100 total)
4. Click **Save**

These users can log in with no warning. Anyone not on the list gets:
> "Error 403: access\_denied"

### Step 4: Update OAuth Redirect URI

1. Left sidebar → **APIs & Services** → **Credentials**
2. Click your **OAuth 2.0 Client ID**
3. Under **Authorized redirect URIs**, add the production URL:
   ```
   https://mailsherlock.space/auth/callback
   ```
4. Keep `http://localhost:8000/auth/callback` for local dev
5. Click **Save**

### Step 5: Export `credentials.json` as an env var

1. In Google Cloud Console → **Credentials** → click your OAuth client
2. Click **Download JSON**
3. Open the file and copy the entire contents
4. Add to `~/mail-sherlock/.env` on the server:
   - Key: `GOOGLE_CREDENTIALS_JSON`
   - Value: paste the full JSON on one line

---

## What the Login Flow Looks Like for Test Users

```
User visits the app
      ↓
Clicks "Connect Gmail"
      ↓
Redirected to Google login
      ↓
Normal account picker (no warning screen)
      ↓
Grants gmail.readonly permission
      ↓
Redirected back to app ✓
```
