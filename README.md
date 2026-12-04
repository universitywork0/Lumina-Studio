# Lumina Studio

Type a topic. Get a finished video and everything you need to publish it.

Lumina Studio is an all-in-one video studio with **36 cooperating agents**. It writes the script, finds **real stock footage and photos** (Pexels, Pixabay, Internet Archive and Wikimedia Commons), records a natural voice-over, edits everything with FFmpeg, and prepares the title, description, tags, thumbnails, subtitles and credits. **No AI-generated video or images are used.** The AI is used for research, writing and planning only. Optional custom creative direction and footage requirements can guide both Shorts and long videos.

- **Shorts:** vertical 1080x1920, up to 90 seconds, karaoke-style captions
- **Long videos:** 1920x1080, up to 30 minutes, chapters, intro and outro cards
- **Live view:** a minimal interface shows each agent working, what it is doing right now, and how it works
- **Account workflows:** Supabase sign-in, personal/team workspaces, reusable templates, project versions, previews, review links, a media library, and a publishing calendar
- **Deployment:** Railway deploys the `backend/` Docker renderer/API and `frontend/` static UI as separate services. PostgreSQL and Supabase Auth are required for hosted deployments.
- **Provider costs:** some providers offer free tiers, but quotas, prices, eligibility and usage charges vary and can change. Check each provider's current terms before production use.

## Quick start (about 10 minutes)

1. Install **Python 3.10+**, **FFmpeg** and **VS Code**: see [docs/SETUP.md](docs/SETUP.md)
2. In VS Code open this folder, then in the terminal:
   ```
   cd backend
   python -m venv .venv
   .venv\Scripts\activate          (Mac/Linux: source .venv/bin/activate)
   pip install -r requirements.txt
   ```
3. Configure provider keys in Railway's **backend service variables**, or in
   an ignored `backend/.env` for local development. Keys are not entered in the web app.
4. From `backend/`, check everything with `python run.py doctor`, then start the API with `python run.py --no-browser`.
5. In a second terminal, run `cd frontend`, `npm install`, and `npm run dev`; open the local URL Vite prints. Configure Supabase Auth and the frontend variables to sign in.

## The guides

| Guide | What it covers |
|---|---|
| [docs/SETUP.md](docs/SETUP.md) | Install, free keys, VS Code, first run, low-RAM tips |
| [docs/USAGE.md](docs/USAGE.md) | Making Shorts and long videos, review screens, uploading and monetization |
| [docs/DATABASE.md](docs/DATABASE.md) | The built-in database: what it stores, how to view, back up and restore |
| [docs/GITHUB.md](docs/GITHUB.md) | Push the project to GitHub safely (without leaking keys) |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Deploy the web console on Cloudflare Pages and the renderer/API on Railway |
| [docs/AGENTS.md](docs/AGENTS.md) | All 36 agents and how each one works |
| [docs/SECURITY.md](docs/SECURITY.md) | The protections built in and what you must still do |
| [docs/01-Admin-and-AI-Agent-Master-Guide.md](docs/01-Admin-and-AI-Agent-Master-Guide.md) | Single-owner administration and behavior of all 36 agents |
| [docs/02-Complete-Application-User-Guide.md](docs/02-Complete-Application-User-Guide.md) | End-user workflows, features and troubleshooting |
| [docs/03-Deployment-and-Credentials-Guide.md](docs/03-Deployment-and-Credentials-Guide.md) | Vercel, Railway, Cloudflare and credential configuration |
| [frontend/public/privacy.html](frontend/public/privacy.html) / [frontend/public/terms.html](frontend/public/terms.html) / [frontend/public/contact.html](frontend/public/contact.html) | Public Privacy Policy, Terms of Service and Contact pages |
| [docs/PROJECT-ARCHITECTURE.md](docs/PROJECT-ARCHITECTURE.md) | Runtime, request flow, data stores and source layout |
| [docs/SECURITY-AND-ADMIN-PERMISSIONS.md](docs/SECURITY-AND-ADMIN-PERMISSIONS.md) | Owner bootstrap, role grants and security limitations |
| [docs/DEPLOYMENT-CHECKLIST.md](docs/DEPLOYMENT-CHECKLIST.md) | Production launch and post-deployment checks |

## The 36 agents

Director · Research · Script writer · Fact-check and editor · Shot planner · Footage finder · Picker · Narrator ·
Music and sound · Editor and renderer · SEO · Thumbnail · Quality assurance · Trend and niche analyst ·
Hook and retention · Visual style director · Compliance and monetization safety · License and attribution ·
Caption and translation · Audio mastering · Repurposing · Publishing package · Analytics and feedback ·
Quota and cost manager · Security guard · Brand memory · Audience researcher · Source citation · Originality reviewer ·
Story structure editor · Accessibility reviewer · Localization reviewer · Thumbnail experiment designer ·
Content calendar planner · Rights and release assistant · Production cost analyst

## Project layout

```
backend/             Python API, agents, renderer, tests, migration scripts and Railway Docker app
  run.py             start the studio / doctor / backup / clean (run commands from backend/)
  data/              created automatically: SQLite database, videos, cache and backups (never commit)
  assets/            optional music and branding
frontend/            Vite browser interface and Railway Docker app
docs/                the guides
```

Deploy `backend/` as the backend Railway service and `frontend/` as a second
Railway service. Set `VITE_API_URL` as a frontend build argument and set
`LUMINA_ALLOWED_ORIGINS` on the backend to the frontend Railway URL.

## Honest limits

- **External providers not live-verified.** Backend automated tests use simulated AI, stock-media and Wikipedia services plus local FFmpeg rendering; they do not verify live provider credentials, Supabase authentication or Railway deployment. Run `python run.py doctor` from `backend/` and verify your configured provider accounts before production.
- **Free means limited.** Free AI and stock APIs have rate limits that change. The studio paces itself, caches searches, falls back between models, and saves progress after every step, but a 30-minute video can take a long time on free tiers.
- **Stock footage cannot illustrate everything.** Abstract or very specific topics produce looser matches. Use the footage review screen to swap clips.
- **A low-end laptop renders slowly.** Use *Draft* quality while testing.
- **No tool can guarantee monetization.** YouTube decides. The studio helps with originality checks, licence records and disclosure, but original value in every video is what counts. See [docs/USAGE.md](docs/USAGE.md).
- Internet Archive records can have incomplete or uploader-declared rights metadata. Verify the item's details and licence before publishing. Unsplash is not included because its API terms require hot-linking rather than downloading.

## Tests

From the repository root, enter `backend/` first, then run:

```
python -m unittest discover -s tests -v
```
Needs FFmpeg. Runs offline with fake services. Rendering tests take a few minutes.
