# ProductVid — laptop quick-start guide

This guide walks you through running the automation **on your own laptop** and then
uploading the project to your own GitHub repo.

Everything you need is inside this folder. Nothing here contains secrets.

---

## 1. What's inside

| Path | Purpose |
|------|---------|
| `productvid/` | The pipeline (Python package) |
| `config/config.yaml` | **Your live config — edit this** (add your affiliate tag) |
| `config/config.example.yaml` | Same config, fully commented (defaults base) |
| `assets/fonts/` | Poppins fonts (SIL OFL 1.1 — free for commercial use) |
| `assets/music/` | 3 royalty-free tracks (CC0 1.0 — public domain) |
| `samples/anker-soundcore-2/` | A sample product so you can test without scraping |
| `demo/` | A sample output video built by the pipeline + its metadata |
| `tests/` | 51 automated tests |
| `.github/workflows/daily-video.yml` | Daily automation for GitHub Actions |
| `requirements.txt` | Python dependencies |
| `.env.example` | Environment variable template (copy to `.env` if you like) |

---

## 2. Install (one time)

You need **Python 3.10+**. `ffmpeg` is bundled through `imageio-ffmpeg` — you do not
have to install it separately.

### Windows (PowerShell)

```powershell
cd path\to\productvid-folder
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### macOS / Linux

```bash
cd path/to/productvid-folder
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Verify the install:

```bash
python -m pytest tests/ -q          # expect: 51 passed
python -m productvid check
```

`check` will show two expected FAILs at first: the affiliate tag placeholder and
missing YouTube credentials. That's normal — fix them in steps 4 and 5.

---

## 3. Test the video engine immediately (no Amazon, no YouTube)

```bash
python -m productvid sample --dir samples/anker-soundcore-2 --dry-run
```

This builds a complete video from the bundled sample product. Open the result:

```
output/B01MTB55WH/B01MTB55WH.mp4
```

Other files in that folder:

- `B01MTB55WH_thumb.jpg` — YouTube thumbnail
- `description.txt` — the exact description that would be uploaded
- `result.json` — full run record (product, copy, music, images)

> The same video is pre-built at `demo/sample-product-video.mp4` for reference.

---

## 4. Set your Amazon affiliate tag

Open `config/config.yaml` and replace `YOUR-TAG-20`:

```yaml
amazon:
  affiliate_tag: "myshop-20"        # <-- your real Associates tag
  marketplace: "amazon.com"         # or amazon.co.uk, amazon.de, amazon.in ...
  category: "electronics"           # electronics, kitchen, home-garden, beauty ...
```

You can also pick the category on the command line with `--category kitchen`.

Test the scraper (needs internet; Amazon may occasionally block):

```bash
python -m productvid scrape --category electronics --top 10
```

If you see `[BLOCKED]`, wait a bit, try a different network (home Wi-Fi instead of
VPN/datacenter), or set `amazon.proxy` in the config.

---

## 5. Connect YouTube (one time)

1. Go to <https://console.cloud.google.com/> and create (or select) a project.
2. **APIs & Services → Library** → enable **YouTube Data API v3**.
3. **APIs & Services → OAuth consent screen**:
   - User type: **External**
   - Fill in app name + your email
   - Add **your own Google account** under **Test users** (or publish the app)
   - Scopes: `youtube.upload` and `youtube.force-ssl`
4. **Credentials → Create credentials → OAuth client ID → Desktop app**.
5. Download the JSON and save it as:

   ```
   secrets/client_secret.json
   ```

   (Create the `secrets` folder if it doesn't exist.)
6. Run the authorization flow (opens your browser):

   ```bash
   python -m productvid auth
   ```

   Sign in with the Google account that owns your YouTube channel.
   This saves `secrets/token.json` — a refreshable token that lasts.

7. Check everything:

   ```bash
   python -m productvid check
   ```

   All lines should be `[ OK ]`.

---

## 6. Build your first real video (local only)

```bash
python -m productvid run --dry-run
```

- Picks the highest-ranked unpublished bestseller in `amazon.category`
- Builds the video in `work/<ASIN>/` and copies the final files to `output/<ASIN>/`
- Does **not** upload

Review the video and `description.txt`. If you want a different product:

```bash
python -m productvid run --asin B0FQFB8FMG --dry-run
```

---

## 7. Upload to YouTube

```bash
python -m productvid run --privacy private
```

This uploads as **private** (recommended for your first run), sets the thumbnail,
posts the first comment with the affiliate link, and records the ASIN in
`data/published.json` so it will never be uploaded again.

After checking the video in YouTube Studio:

- Pin the first comment (the API can't pin — click **Pin** in Studio)
- Switch visibility to **Public** or **Unlisted**

For future runs you can pass `--privacy public` directly:

```bash
python -m productvid run --privacy public --category kitchen
```

Optional:

```bash
# Vertical YouTube Shorts (1080x1920)
python -m productvid run --vertical --category beauty --privacy private

# Schedule publication (requires private)
python -m productvid run --privacy private --publish-at 2026-12-20T15:00:00Z
```

---

## 8. Push to your own GitHub repository

The zip has **no `.git` folder** and **no secrets**. From the unzipped folder:

```bash
git init
git add .
git commit -m "Initial commit: ProductVid automation"
git branch -M main
git remote add origin https://github.com/<your-username>/<your-repo>.git
git push -u origin main
```

Check what will be committed — `secrets/`, `.venv/`, `output/`, `work/`, `data/`
and `.env` are already in `.gitignore`.

### Enable the daily automation

1. Push the repo (`.github/workflows/daily-video.yml` is included).
2. In GitHub → **Settings → Secrets and variables → Actions**, add:

   | Secret | Value |
   |--------|-------|
   | `AMAZON_AFFILIATE_TAG` | your Associates tag, e.g. `myshop-20` |
   | `YOUTUBE_CLIENT_SECRET_JSON` | full contents of `secrets/client_secret.json` |
   | `YOUTUBE_TOKEN_JSON` | full contents of `secrets/token.json` |

3. Optional variable: `AMAZON_MARKETPLACE` (defaults to `amazon.com`).
4. Go to the **Actions** tab → *Daily Amazon product video* → **Run workflow** to
   test it manually.

> Note: GitHub's servers use datacenter IPs which Amazon sometimes blocks. If the
> workflow fails on the scraping step, run the pipeline on your own laptop / a VPS
> instead, or configure `amazon.proxy`.

---

## 9. Day-to-day commands

| Command | What it does |
|---------|--------------|
| `python -m productvid run --dry-run` | Build a video locally, no upload |
| `python -m productvid run --privacy private` | Build + upload privately |
| `python -m productvid run --privacy public --category kitchen` | Build + publish |
| `python -m productvid scrape --category electronics --top 10` | Preview bestsellers |
| `python -m productvid sample --dir samples/anker-soundcore-2 --dry-run` | Offline test |
| `python -m productvid upload output/<ASIN>/<ASIN>.mp4` | Re-upload an existing video |
| `python -m productvid check` | Validate config/credentials/tools |
| `python -m pytest tests/ -q` | Run the test suite |

---

## 10. Troubleshooting

| Problem | Solution |
|---------|----------|
| `[BLOCKED]` from Amazon | Wait, switch network, or set `amazon.proxy` in config. Datacenter IPs get flagged. |
| `No products parsed` | Amazon changed its page markup — run `scrape --top 5` and check `productvid/scraper.py` selectors. |
| `OAuth client secret not found` | Put the downloaded JSON at `secrets/client_secret.json`. |
| `invalid_grant` | Delete `secrets/token.json` and run `python -m productvid auth` again. |
| Upload video stays private | Normal for new unaudited API projects until Google's audit completes. |
| Video build fails in ffmpeg | Run `python -m productvid check` to confirm ffmpeg is found. |
| No sound in video | Make sure `assets/music/` is populated (it is in this zip). |

---

## Legal / policy reminders

- **Affiliate disclosure** is added automatically to every description, first
  comment, and the video outro card — required by the Amazon Associates Operating
  Agreement.
- **Scraping** Amazon is against their Conditions of Use. This tool is polite
  (delays, retries, stops on bot checks), but the sanctioned long-term option is
  the **Product Advertising API (PA-API)**.
- **Music** in `assets/music/` is CC0 1.0 (public domain). **Fonts** are SIL OFL 1.1.
  Both are safe for YouTube monetisation. See `assets/music/SOURCES.md` and
  `assets/fonts/OFL.txt`.

See `README.md` for the full documentation.
