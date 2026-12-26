# Deploying on free services

Website + API + chatbot: **Render** (Docker, free plan). Email pipeline: **GitHub Actions** every 30 minutes.
Database: **Neon**. LLM: **Groq**. Never put real values in this file.

## 1. Render
1. Sign up at render.com. Stop if it asks for a card.
2. New > Blueprint > pick this repo. It reads `render.yaml` and asks for the values below.

| Name | Value |
|---|---|
| `PUBLIC_URL` | `https://<your-service>.onrender.com`, no slash at the end |
| `DATABASE_URL`, `FERNET_KEY`, `JWT_SECRET`, `GROQ_API_KEY` | same as the local `.env` |
| `GOOGLE_CLIENT_CONFIG` | the whole content of `credentials.json` |
| `VITE_VAPID_PUBLIC_KEY` | same as the local `.env` |

`FERNET_KEY` must be the same everywhere, or saved Google tokens cannot be read.
If the real address differs from the guess, correct `PUBLIC_URL` and deploy again.

## 2. Google Cloud Console
Open the OAuth client and add this authorised redirect URI: `https://<your-service>.onrender.com/oauth/callback`.
Keep the localhost one for development. In "Testing" mode, add each person's address as a test user.

## 3. GitHub Actions
Repo > Settings > Secrets and variables > Actions.
- **Secrets:** `DATABASE_URL`, `FERNET_KEY`, `GROQ_API_KEY`, `VAPID_PRIVATE_KEY` (the content of `private_key.pem`).
- **Variables:** `PUBLIC_URL`, and `PIPELINE_ENABLED` = `true` to switch it on.

Then Actions > Check email > Run workflow. Logs of a public repo are public; ours show only ids and statuses.

## 4. Check the live site
1. `/healthz` shows `{"status":"ok"}`.
2. Log in, open the dashboard, ask the chatbot one question, turn on notifications.
3. Watch memory in Render during the chat question (limit 512 MB).

## Database changes
Not automatic. Run `alembic upgrade head` from the laptop before deploying code that needs them.

## When something breaks
- **The pipeline job is red:** a user was skipped, most often because Google access expired (7 days in Testing mode). Log in on the site again.
- **Pause the pipeline:** set `PIPELINE_ENABLED` to `false`.
- **No runs any more:** GitHub turns off timed jobs after 60 days without repo activity. Enable it again in the Actions tab.
- **First visit takes about a minute:** the free server was asleep.
