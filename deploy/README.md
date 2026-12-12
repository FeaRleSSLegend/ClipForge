# Putting ClipForge online (AWS EC2)

ClipForge is one Python server that also serves the web page, so hosting it means running one machine.
There is no separate front-end to deploy.

## Which machine?

| Machine | Speech-to-text | Price (us-east-1, on demand) | $80 lasts about | Notes |
|---|---|---|---|---|
| **g4dn.xlarge** (NVIDIA T4 GPU, 4 vCPU, 16 GB) | Fast, uses the accurate model | about $0.53 / hour | 150 hours switched on | Needs a GPU quota request first (below) |
| **c7i.xlarge** (4 vCPU, 8 GB, no GPU) | Several times slower; uses the lighter "base" model | about $0.18 / hour | 450 hours switched on | Fine for a few people and videos up to about 30 min |
| c7i-flex.large (2 vCPU, 4 GB) | Slow | Covered by the Free plan | – | Only for trying the setup; rendering is slow |

You pay for every hour the machine is **on**, plus a little for its disk (about $3 a month for 40 GB) and its public IP address (about $3.60 a month).
Stopping the machine stops the hourly charge. **A GPU isn't needed all the time.** A good pattern is to run the cheap CPU machine for everyday use and switch to the GPU machine when lots of people are using it, or to run the GPU machine only during the hours you're testing.

### Before you start: two account settings

1. **Free plan vs Paid plan.** New AWS accounts on the *Free plan* can only start small "free tier" machines.
   To use a GPU machine or c7i.xlarge, upgrade to the *Paid plan* (Billing → Upgrade plan). Your unused credits keep working after the upgrade; you're only charged once they run out.
   Set a **budget alert** straight away: Billing → Budgets → Create budget → "Zero spend" or a monthly budget of, say, $10.
2. **GPU quota.** New accounts start with a limit of 0 GPU machines. Open *Service Quotas → Amazon EC2 → "Running On-Demand G and VT instances"* in the region you'll use, and request **4** (that's one g4dn.xlarge).
   Approval usually takes from a few hours to a couple of days. The CPU machine needs no request.

## Set up (about 15 minutes)

1. **Launch the machine.** EC2 → Launch instance.
   - GPU: AMI **"Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 22.04)"** (the NVIDIA driver is already installed), type `g4dn.xlarge`.
   - CPU: AMI **Ubuntu Server 24.04**, type `c7i.xlarge`.
   - Disk: 40 GB gp3.
   - Key pair: create one and keep the `.pem` file.
   - Security group: allow **SSH (22) from My IP**, **HTTP (80)** and **HTTPS (443)** from anywhere.
2. **Give it a fixed address** (optional but recommended): EC2 → Elastic IPs → Allocate → Associate with the machine. Without it, the address changes every time you stop and start.
3. **Copy ClipForge to it.** From the clipforge folder on your laptop (Git Bash or PowerShell):
   ```
   scp -i your-key.pem -r engine web deploy server.py requirements.txt ubuntu@YOUR_IP:~/clipforge/
   ```
   (Or push the project to a private GitHub repo and `git clone` it on the server.)
4. **Run the setup script** on the server:
   ```
   ssh -i your-key.pem ubuntu@YOUR_IP
   cd ~/clipforge
   sudo bash deploy/setup_ubuntu.sh              # uses https://YOUR-IP.sslip.io
   sudo bash deploy/setup_ubuntu.sh clips.yourdomain.com   # if you own a domain (point its A record at YOUR_IP first)
   ```
   The script installs ffmpeg, Python packages, the CUDA libraries (only on a GPU machine), a service that restarts ClipForge if it crashes, and Caddy, which gets a free HTTPS certificate.
5. **Open the address it prints and create your account right away.** The first account becomes the **admin**: it can open Settings, add API keys and has no limits.

## Accounts and limits

- **Guests** (no account) can analyse 1 video a day, up to 20 minutes long, and render 3 clips. Their projects are deleted after 24 hours. If they create an account, their projects move into it.
- **Accounts** get 10 videos a day up to 3 hours long and 60 renders. Projects are kept for 30 days.
- **Admin** has no limits and its projects are never deleted.

Change the numbers in `workspace/config.json` on the server, then `sudo systemctl restart clipforge`:
```json
{ "whisper_model": "small",
  "limits": { "guest": { "projects": 2, "max_minutes": 15 },
              "user":  { "projects": 20 } } }
```

On your own computer (`run.bat`) nothing changes: you're the admin automatically and no sign-in is needed.

## YouTube links from a server

YouTube often blocks downloads from cloud servers ("Sign in to confirm you're not a bot"), even when the same link works on your laptop. Uploading a file always works. To make links work more often:

1. Export cookies from a browser signed in to a **spare** YouTube account (extension "Get cookies.txt LOCALLY"), and copy the file to `~/clipforge/workspace/cookies.txt` on the server. Don't use your main Google account.
2. If that's not enough, use a residential proxy: add `Environment=CLIPFORGE_PROXY=http://user:pass@host:port` to `/etc/systemd/system/clipforge.service`, then `sudo systemctl daemon-reload && sudo systemctl restart clipforge`.

## Everyday commands

```
sudo systemctl status clipforge        # is it running?
sudo journalctl -u clipforge -f        # live log
sudo systemctl restart clipforge       # after changing files or config
```
To update the code, copy the changed files again (step 3) and restart.
Projects, accounts and settings live in `~/clipforge/workspace` (accounts are in `clipforge.db`). Back that folder up before you terminate a machine.
