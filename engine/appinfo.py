"""App identity: version, where updates and feedback go, and the (optional) usage-stats project.
Edit these before building a release."""
import os

VERSION = "0.9.0"

# Update check: GitHub's "latest release" for this repo. Only works while the repo is public
# (a private repo answers 404 and the check stays quiet).
GITHUB_REPO = "FeaRleSSLegend/ClipForge"
UPDATE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
DOWNLOAD_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"

# Where the in-app "Send feedback" button points: a WhatsApp group invite, a Google Form, or GitHub issues.
FEEDBACK_URL = os.environ.get("CLIPFORGE_FEEDBACK_URL", f"https://github.com/{GITHUB_REPO}/issues/new")

# Anonymous usage stats (only sent if the person says yes on first launch).
# Create a free project at posthog.com and paste its "Project API key" (starts with phc_). Empty = off.
POSTHOG_KEY = os.environ.get("CLIPFORGE_POSTHOG_KEY", "")
POSTHOG_HOST = os.environ.get("CLIPFORGE_POSTHOG_HOST", "https://us.i.posthog.com")
