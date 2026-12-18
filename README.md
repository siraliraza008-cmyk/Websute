# ProductVid — Amazon Best Seller → YouTube video, fully automated

Picks a top product from an **Amazon Best Sellers** list, builds a polished product
video using **only the product's own images** with **royalty-free music**, and uploads
it to **YouTube** with the product name as the title and your **Amazon Associates
affiliate link** in the description and first comment.

```
Amazon Best Sellers  ──▶  product page scrape  ──▶  download product images
                                                          │
        YouTube (title = product name, link in description + first comment)
                                                          │
                            ◀──  ffmpeg render: Ken Burns + overlays + music
```

---

## Contents

- [What it does](#what-it-does)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Commands](#commands)
- [Testing without scraping](#testing-without-scraping)
- [YouTube OAuth setup (one-time)](#youtube-oauth-setup-one-time)
- [Running it automatically](#running-it-automatically)
- [Output files](#output-files)
- [Notes on title, link and disclosure](#notes-on-title-link-and-disclosure)
- [Scraping caveats & alternatives](#scraping-caveats--alternatives)
- [Music & fonts licensing](#music--fonts-licensing)
- [Troubleshooting](#troubleshooting)

---

## What it does

| Step | What happens | Module |
|------|--------------|--------|
| 1 | Fetch a category's Best Sellers page, parse ranked ASINs (skips already-published ones) | `productvid/scraper.py` |
| 2 | Open the top candidate's product page, parse title, price, rating, bullets, image gallery | `productvid/scraper.py` |
| 3 | Download product images (validated, de-duplicated, upscaled to 1600px) | `productvid/scraper.py` |
| 4 | Compose slides with Pillow: blurred backdrop, product card, badge, feature chips, stats | `productvid/images.py` |
| 5 | Render with ffmpeg: Ken Burns zoom/pan on each photo, static text overlay, crossfades, music bed, loudness −14 LUFS | `productvid/video.py` |
| 6 | Generate title, description, tags and first comment (affiliate link + disclosure) | `productvid/copywriter.py` |
| 7 | Upload to YouTube via Data API v3 (resumable, thumbnail, playlist, first comment) | `productvid/youtube.py` |
| 8 | Record the ASIN in `data/published.json` so it is never uploaded twice | `productvid/state.py` |

**Only the product's images are used** — no stock footage, no generated imagery.
**Music is CC0 1.0** (public-domain dedication), bundled in `assets/music/`.

---

## Quick start

```bash
git clone <your-repo> && cd Websute
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1) Edit config
cp config/config.example.yaml config/config.yaml     # already exists in this repo
#    set amazon.affiliate_tag to your real Associates tag (e.g. myshop-20)

# 2) YouTube credentials (one-time — see below)
#    put your OAuth client JSON at secrets/client_secret.json
python -m productvid auth

# 3) Validate everything
python -m productvid check

# 4) Build a video locally first (no upload)
python -m productvid run --dry-run

# 5) Run for real — creates a PRIVATE YouTube upload
python -m productvid run --privacy private
```

> **First run tip:** uploads default to `private` so you can review the video in YouTube
> Studio before making it public. Set `privacy_status: public` in `config/config.yaml`
> or pass `--privacy public` once you trust the output.

---

## Configuration

`config/config.yaml` is the live config; `config/config.example.yaml` holds the same
structure with extra comments and is used as the defaults base.

### Amazon

| Key | Default | Notes |
|-----|---------|-------|
| `amazon.affiliate_tag` | `YOUR-TAG-20` | **Required.** Your Associates tag. Env: `AMAZON_AFFILIATE_TAG` |
| `amazon.marketplace` | `amazon.com` | `amazon.co.uk`, `amazon.de`, `amazon.in`, … Env: `AMAZON_MARKETPLACE` |
| `amazon.category` | `electronics` | Best Sellers node slug: `electronics`, `home-garden`, `kitchen`, `beauty`, `sporting-goods`, `toys-and-games`, `office-products`, `pet-supplies`, `hpc`, `fashion` |
| `amazon.scan_top_n` | `12` | How many ranked products to consider |
| `amazon.skip_published` | `true` | Skip ASINs already in `data/published.json` |
| `amazon.min_images` | `3` | Minimum usable images needed to build a video |
| `amazon.request_delay_seconds` | `2.5` | Polite delay between Amazon requests |
| `amazon.proxy` | *(unset)* | Optional proxy if your datacenter IP is blocked |

### Video

| Key | Default | Notes |
|-----|---------|-------|
| `video.orientation` | `horizontal` | `horizontal` = 1920×1080, `vertical` = 1080×1920 (Shorts) |
| `video.seconds_per_image` | `3.8` | Slide duration |
| `video.transition_seconds` | `0.45` | Cross-dissolve length |
| `video.intro_seconds` / `outro_seconds` | `2.8` / `3.6` | Title card / CTA card |
| `video.music_volume` | `0.55` | Pre-normalisation volume |
| `video.target_lufs` | `-14.0` | YouTube-friendly loudness |

### YouTube

| Key | Default | Notes |
|-----|---------|-------|
| `youtube.privacy_status` | `private` | `private` / `unlisted` / `public` |
| `youtube.publish_at` | *(empty)* | ISO-8601 schedule time (requires `private`) |
| `youtube.category_id` | `28` | 28 = Science & Technology |
| `youtube.synthetic_media` | `false` | Set `true` only if you add AI-generated/altered content that could mislead |
| `youtube.paid_product_placement` | `true` | Declares paid promotion (affiliate links) |
| `youtube.custom_thumbnail` | `true` | Upload a 1280×720 thumbnail from the intro frame |

---

## Commands

```bash
python -m productvid <command> [options]
```

| Command | What it does |
|---------|--------------|
| `run` | Full pipeline: scrape → build → upload. Options: `--asin`, `--category`, `--dry-run`/`--no-upload`, `--allow-published`, `--music`, `--privacy`, `--publish-at`, `--horizontal`, `--vertical` |
| `build` | Same as `run --dry-run` (local video only) |
| `sample` | Build from a local folder (`--dir samples/anker-soundcore-2`) — no scraping |
| `scrape` | Print the current bestsellers list (`--category`, `--top N`) |
| `upload` | Upload an already-built video using its `result.json` metadata |
| `auth` | Run the YouTube OAuth flow once and cache `secrets/token.json` |
| `check` | Validate config, affiliate tag, credentials, ffmpeg, music, fonts |

Examples:

```bash
# Pick the next unpublished bestseller in Kitchen and build it locally
python -m productvid run --category kitchen --dry-run

# Specific product, upload as unlisted
python -m productvid run --asin B0FQFB8FMG --privacy unlisted

# Vertical Shorts version, scheduled for tomorrow 15:00 UTC
python -m productvid run --vertical --privacy private --publish-at 2026-12-19T15:00:00Z

# Re-upload a previously built video
python -m productvid upload output/B01MTB55WH/B01MTB55WH.mp4
```

Exit codes: `0` ok · `1` error · `2` config/affiliate tag problem · `3` Amazon blocked/CAPTCHA · `4` YouTube error.

---

## Testing without scraping

The repo ships a sample product (`samples/anker-soundcore-2/`), so you can build a
complete video without touching Amazon:

```bash
python -m productvid sample --dir samples/anker-soundcore-2 --dry-run
```

Output lands in `output/B01MTB55WH/` (video, thumbnail, `description.txt`, `result.json`).

Run the test suite:

```bash
python -m pytest tests/ -q      # 50 tests: parsers, links, copy, video render, YouTube client
```

---

## YouTube OAuth setup (one-time)

1. Go to <https://console.cloud.google.com/> → create (or pick) a project.
2. **APIs & Services → Library** → enable **YouTube Data API v3**.
3. **APIs & Services → OAuth consent screen**:
   - User type: *External*, fill the required fields.
   - Add your own Google account under **Test users** (or publish the app).
   - Scopes: `youtube.upload` and `youtube.force-ssl`.
4. **Credentials → Create credentials → OAuth client ID → Desktop app**.
   Download the JSON to `secrets/client_secret.json`.
5. Run the auth flow once on a machine with a browser:

   ```bash
   python -m productvid auth
   ```

   Sign in with the account that owns the target YouTube channel. A refreshable
   `secrets/token.json` is saved (git-ignored, mode `600`).

Scopes used:
- `https://www.googleapis.com/auth/youtube.upload` — `videos.insert`
- `https://www.googleapis.com/auth/youtube.force-ssl` — first comment, playlist, thumbnail

> **Quota:** default is 10,000 units/day + a separate video-uploads bucket
> (100 uploads/day). One upload costs 1 unit in the uploads bucket; a first comment
> costs 50 units. Plenty for a daily channel.

### Headless servers

`auth` uses `InstalledAppFlow.run_local_server` — on a headless box it prints a URL
you can open on any machine and paste the code back, or you can authenticate locally
and copy `secrets/token.json` to the server (it is a bearer token — treat it like a
password; it is git-ignored and chmod 600).

---

## Running it automatically

### GitHub Actions (included)

`.github/workflows/daily-video.yml` runs daily at 14:00 UTC and on manual dispatch.

Add repository **secrets**:

| Secret | What it is |
|--------|------------|
| `YOUTUBE_CLIENT_SECRET_JSON` | Full contents of `secrets/client_secret.json` |
| `YOUTUBE_TOKEN_JSON` | Full contents of `secrets/token.json` (after `auth`) |
| `AMAZON_AFFILIATE_TAG` | Your Associates tag |

Optional repository **variable**: `AMAZON_MARKETPLACE` (default `amazon.com`).

> ⚠️ **Amazon may block GitHub Actions IPs** (they are datacenter ranges). If the run
> fails with `[BLOCKED]` / HTTP 503, set `amazon.proxy` in the config or run the
> scraper on a residential connection / a small VPS. The video + upload steps are not
> affected — only the scraping step.

### Cron

```cron
0 14 * * * cd /opt/productvid && .venv/bin/python -m productvid run --privacy private >> /var/log/productvid.log 2>&1
```

---

## Output files

```
output/<ASIN>/
├── <ASIN>.mp4        # finished video (H.264 + AAC, BT.709, 1920×1080 or 1080×1920)
├── <ASIN>_thumb.jpg  # 1280×720 thumbnail
├── description.txt   # exact description used on YouTube
└── result.json       # full run record: product, copy, upload id/url, music, images

work/<ASIN>/          # intermediate slides, slides_base/overlay, ffmpeg segments

data/published.json   # every ASIN ever uploaded, with video id + timestamp
```

---

## Notes on title, link and disclosure

- **Title = product name.** YouTube titles are not clickable, so a URL in the title
  does nothing and can read as spam. The affiliate link goes in the **description**
  and the **first comment**, and the outro card in the video says *“Link in description”*.
- **Associates disclosure.** The line *“As an Amazon Associate I earn from qualifying
  purchases.”* is appended to every description and first comment, and shown on the
  outro card. Amazon’s Operating Agreement requires it.
- **Paid promotion.** The upload sets `paidProductPlacementDetails.hasPaidProductPlacement = true`.
- **First comment pinning.** The Data API can create a top-level comment
  (`commentThreads.insert`, 50 units) but **cannot pin it** — pinning is a YouTube
  Studio action. After a successful upload the CLI prints a reminder. (Channels need
  *advanced features* enabled to pin comments.)
- **Synthetic media.** Slideshow videos do not need the AI-disclosure label. If you
  later add synthetic voiceover/alterations, set `youtube.synthetic_media: true`.

---

## Scraping caveats & alternatives

Scraping Amazon is **against Amazon’s Conditions of Use** and markup changes without
notice. This implementation is built to be as polite and robust as possible:

- rotating browser User-Agents, realistic headers, 2.5 s delay, retries with backoff
- multiple selector strategies per field + JSON-LD / colorImages script fallbacks
- detects bot challenges and **stops with `BlockedError`** instead of hammering
- optional proxy, configurable delays, image size normalisation via URL modifiers

The **recommended long-term integration** is the official **Product Advertising API
(PA-API)** — it gives licensed product data, images and prices, and is the only
method sanctioned by Amazon. `productvid/scraper.py` keeps parsing and fetching
separable, so swapping in a PA-API client later is a contained change.

Amazon’s policies also change the rules for displaying Amazon content: the Associates
Program Operating Agreement requires accurate pricing (prices change hourly), and
prices shown in the video are a snapshot — the description says “check current price”.

---

## Music & fonts licensing

| Asset | Source | License |
|-------|--------|---------|
| `assets/music/*.mp3` | [uncle-sheepsky/duru-cc0-bgm](https://github.com/uncle-sheepsky/duru-cc0-bgm) — code-synthesised | **CC0 1.0** (public domain dedication) |
| `assets/fonts/Poppins-*.ttf` | [google/fonts](https://github.com/google/fonts/tree/main/ofl/poppins) | **SIL Open Font License 1.1** (`assets/fonts/OFL.txt`) |

Both are safe for YouTube monetisation. See `assets/music/SOURCES.md`. To use different
music, drop any track you have a license for into `assets/music/` and add an entry to
`assets/music/credits.json`; add a license line to `assets/music/SOURCES.md`.

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `[BLOCKED]` / HTTP 503 from Amazon | Datacenter IP flagged. Wait, set `amazon.proxy`, or switch to PA-API. |
| `No products parsed from …` | Amazon changed markup. Run `scrape --top 5` and inspect; selectors live in `parse_bestsellers` / `parse_product_page`. |
| `Only N usable images` | Product page had too few high-res images. `min_images` is configurable; the pipeline tries the next bestseller candidate. |
| `[YOUTUBE ERROR] OAuth client secret not found` | Do the one-time setup above and place `secrets/client_secret.json`. |
| `invalid_grant` / token expired | Delete `secrets/token.json` and run `python -m productvid auth` again. |
| Upload stuck at `private` | Uploads from an unaudited API project may be locked private until you complete Google’s API audit — normal for new projects. |
| No ffmpeg on PATH | `imageio-ffmpeg` bundles a static ffmpeg; the pipeline falls back to it automatically. |
| Video too long / Shorts | `--vertical` + tighten `seconds_per_image`, `intro_seconds`, `outro_seconds` (keep total ≤ 60 s for Shorts). |
