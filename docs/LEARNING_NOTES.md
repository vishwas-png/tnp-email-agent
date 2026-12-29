# Learning Notes

Raw notes written after each build task. Source material for the teaching phase.

---

## Stage 1 — Repo cleanup (2026-11-04)

### What was built
- New `.gitignore`: secrets (`.env`, `.env.*`, `*.pem`, `credentials.json`, `client_secret*.json`, `token.json`), Python (`venv/`, `__pycache__/`), DB files (`*.db`, `*.db-journal`, `*.sqbpro`), frontend (`node_modules/`, `dist/`).
- Stopped tracking `venv/` (8,796 files) and `tnp_agent.sqbpro`.
- `requiremnets.txt` renamed to `requirements.txt` and rewritten as direct dependencies only.
- Git history rewritten with `git filter-repo` to remove `venv/`, `tnp_agent.db` and `tnp_agent.sqbpro` from every commit. Pack size went from 90.66 MiB to 80 KiB.
- The Google OAuth client was replaced and Gmail was reconnected.

### What went wrong (the incident)
- `tnp_agent.sqbpro` is a DB Browser project file. It saves your SQL tabs, so it saved a Google client secret, an access token and a refresh token in plain text. It was committed in the Stage 6 commit, to a **public** repo.
- `tnp_agent.db` was committed earlier (Stage 5) with 128 real email bodies. No tokens: the `token_json` column did not exist yet.
- `.gitignore` listed `.venv/` but the folder was named `venv/`. One character, 8,796 files.

### Why this order: rotate first, then rewrite
- Rewriting history does **not** un-leak a secret. Anyone could have cloned the repo, bots scan GitHub for keys, and forks keep old commits. So the secret had to be made useless first (rotation). The rewrite only stops further exposure.
- Rotation here: the old OAuth client was deleted (Google likely auto-disabled it after detecting the leak). A refresh token belongs to the client that issued it, so deleting the client killed the leaked tokens too. The stored DB token was dead as well, so Gmail was reconnected through `/connect-gmail`.

### Key concepts
- **Untrack vs ignore:** `.gitignore` only affects files git does not track yet. A tracked file stays tracked until `git rm --cached`.
- **`git rm --cached`:** removes the file from git's index, keeps it on disk.
- **Why untrack before `filter-repo`:** filter-repo ends with a hard reset. If `venv/` was still tracked, the reset would have deleted the real virtualenv from disk.
- **History rewrite cost:** every commit hash changes, so a force push is needed and any other clone must re-clone. filter-repo also removes the `origin` remote on purpose, to stop an accidental push.
- **Direct vs transitive dependencies:** the old file was a `pip freeze` (59 lines, every sub-dependency) yet still missed fastapi, uvicorn, sqlmodel, APScheduler, PyJWT and pywebpush. The new file lists only packages the code imports, pinned to tested versions. pip resolves the rest.
- **Testing a requirements file:** the only honest test is a fresh venv. The working venv hides missing entries because the package is already installed.
- **`redirect_uri_mismatch`:** Google compares the redirect URI in the request with the list saved on the OAuth client, character by character (http vs https, localhost vs 127.0.0.1, port, trailing slash).

### Other options considered
- **BFG Repo-Cleaner** instead of filter-repo: also works, needs Java. filter-repo is what the git docs recommend.
- **Keep the full freeze** for exact reproducibility: a lock tool (pip-tools, uv) is the clean way to get both a short input file and a full lock file. Not needed yet.

### Known limits / follow-ups
- The scan after the rewrite was pattern-based. A secret in an unusual format could still be missed.
- GitHub may keep old commits reachable by hash for a while (cached views, forks). Rotation is what actually protects us.
- `CLAUDE.md` and `CLAUDE_CODE_PROMPT.md` are not committed (personal notes, public repo).
- Cookie flags and POST `/refresh-token` moved to Stage 2, together with the other auth fixes.

---

## Stage 2a — Pipeline reliability (2026-11-04)

### What was built
- **Gmail pagination:** `list_message_ids` follows `nextPageToken`. Live check: 417 emails were waiting since the bookmark; the old code took the newest 100 only.
- **Oldest first + per-run cap (`MAX_EMAILS_PER_RUN = 50`):** fetch all IDs, process the oldest 50, rest next run.
- **First sync window:** a new user (no bookmark) gets `newer_than:30d`, not years of mail.
- **Quote stripping:** the reply header must be a whole line ending in `wrote:` (one wrapped line allowed).
- **Push:** `webpush` was outside the loop (only the last device got it; zero devices crashed). Now every device is tried in its own `try`; 404/410 deletes the subscription.
- **Pipeline:** `process_user` per user inside `try` (one broken user no longer stops the others). Notify errors are caught too.
- **Retry cap:** a crash writes an extraction row with status `error` and `retry_count + 1`; after 3 attempts it becomes `failed_error` and is not retried. No schema change: existing columns reused.
- **Timezones:** one helper module `backend/timeutils.py` (`as_utc`, `to_ist`). Push deadline now shows IST.
- **Recency check fixed:** compares aware UTC datetimes. Applies to both passes.
- **`classify_node`** now gets the subject.
- `echo=True` removed from the engine (it printed every query with values, including email bodies).
- First pytest suite: 19 tests in `tests/`. `pytest.ini` limits collection to `tests/` so the manual root scripts never run.

### Why this design
- **The bookmark bug (most important).** Bookmark = newest saved `received_at`. Gmail lists newest first. If a run saves only the newest N, the bookmark jumps past the older ones and the next query (`after:bookmark`) never sees them. Fix: process oldest first. Then the bookmark only moves forward over emails already saved, and a capped or crashed run resumes where it stopped.
- **Why save the email before the LLM call:** if the LLM crashes, the email is already in the DB, so pass "stuck emails" finds it. Saving after the LLM would lose it (the bookmark already moved).
- **Why stuck pass runs first:** otherwise an email that fails in the new-email pass is retried again in the same run, using two of its three attempts at once.
- **Why a recency window for notifications:** "notify only brand-new emails" needs a definition. 1 hour after `received_at` is it. Catch-up runs (like these 417) send no pushes.
- **Why `as_utc` treats naive as UTC:** SQLite has no timezone type and returns naive datetimes. We always store UTC, so naive means UTC. The old code compared naive with aware and crashed with `TypeError`.

### Edge cases and limits
- Scheduler down for more than 1 hour: those emails are saved but never notified. Intended trade-off.
- `retry_count` now means two things: validation retries (on success) and crash attempts (on failure). Documented, not ideal.
- A missing `summary` raises a Pydantic error before `validate_node`, so it counts as a crash attempt, not a validation retry.
- Dedup is still global on `gmail_message_id` (unique constraint), not per user. Fine for Gmail in practice; revisit with Postgres.
- `MAX_EMAILS_PER_RUN` and `INITIAL_SYNC_DAYS` are guesses, not measured.
- VAPID `sub` claim is still a placeholder email. Fix at deployment.

### Testing
- Fake Gmail service with paging; in-memory SQLite with `StaticPool`; fake LLM and fake `webpush`.
- Tests set fake env keys before importing the backend; `load_dotenv()` does not override existing variables, so the real `.env` is never used.

---

## Stage 2b — Auth and security (2026-11-04)

### What was built
- **Login identity from Google.** `/oauth/callback` used to trust the `state` query value as the user's email. Anyone could open `/connect-gmail?email=victim@...`, log in with their *own* Google account, and get a JWT for the victim (and overwrite the victim's Gmail token). Now the callback asks Gmail whose token it is (`users.getProfile` → `emailAddress`) and logs in that account. No scope change: `gmail.readonly` already allows `getProfile`.
- **Random OAuth `state`:** `secrets.token_urlsafe(32)` stored in an `oauth_state` cookie for 10 minutes; the callback compares with `secrets.compare_digest` and deletes the cookie. This blocks login CSRF (an attacker making your browser finish *their* login).
- **Signup:** the callback now uses `get_or_create_user`, so a new Google account gets a user row. In Google "testing" mode only listed test users can get through consent anyway.
- **JWT `type` claim:** access tokens say `"access"`, refresh tokens `"refresh"`; `verify_token(token, expected_type)` rejects the wrong one. Before, a stolen 30-day refresh token worked as an access token.
- **One cookie helper** (`set_cookie`): `httponly`, `samesite="lax"`, `path="/"`, `max_age` equal to the token lifetime, `secure` from `COOKIE_SECURE` env (off on localhost, on in production).
- **`/refresh-token` is POST.** GET must not change state (browsers, prefetchers and link previews fire GETs freely). Frontend dashboard updated.
- **`get_current_user` dependency** replaces the copied cookie → JWT → DB lookup in `/notices` and `/save-subscription`.
- Callback handles `?error=access_denied` (user pressed Cancel) with a clear 400 instead of a 422.

### Key concepts
- **`state` vs PKCE:** `state` ties the callback to the browser that started the login (CSRF). PKCE ties the token exchange to the client that started it (code interception). We use a confidential client with a secret, so PKCE is optional here; `state` is not.
- **SameSite=Lax:** cookies are sent on top-level GET navigation from other sites (so the Google redirect back to us still carries `oauth_state`), but not on cross-site POST/fetch. That is why state-changing routes must be POST.
- **httpOnly:** JS cannot read the cookie, so XSS cannot steal the token. XSS can still *use* it while the page is open.
- **Secure:** cookie only sent over HTTPS. Must be on in production, off on `http://localhost` or the browser drops the cookie.

### Limits
- Logout still does not exist (Stage 3). Tokens cannot be revoked server-side; a stolen refresh token works for 30 days.
- Old cookies issued before this change have no `type`, so they are rejected once. The user just logs in again.
- Production cookie setup depends on hosting: if the frontend and API end up on different sites, `SameSite=Lax` cookies are not sent on `fetch` and we would need same-site hosting or `SameSite=None; Secure`. Decide in Stage 7.
- `REDIRECT_URI` and CORS origin are still hard-coded to localhost (Stage 7).

---

## Stage 3 — Login polish (2026-11-04)

### What was built
- **`apiFetch` (`frontend/src/api.js`):** one wrapper for every API call. Sends cookies; on 401 calls `POST /refresh-token` once and retries once; a second 401 fires an `auth:expired` event and throws `AuthError`. Parallel 401s share one refresh (a module-level promise), so three requests failing together cause one refresh, not three.
- **Auth context:** `AuthProvider` calls `/me` on load. Status is `loading`, `in`, `out`, or `error` (server unreachable — not the same as logged out, so we show "Try again", not the login page).
- **`ProtectedRoute` + `AppLayout`:** every page except `/login` is protected. Header with email and Log out lives in one layout, not on each page.
- **Login page** with "Continue with Google" and a line on what access is requested. Callback now **redirects** to the app (`/` on success, `/login?error=denied|state` on failure) instead of showing JSON.
- **`/me`** returns email and name. **`POST /logout`** clears both cookies.
- **Push subscriptions upsert by `endpoint`.** Same device twice = one row (keys updated). If another user logs in on the same browser, the row moves to them.
- **Notifications:** auto-prompt once after first login (remembered in `localStorage`), banner on Home for each permission state: not asked (button), blocked (how to unblock), unsupported. If already granted, the subscription is re-sent on each Home visit so the backend stays in sync.
- Dead (404/410) subscriptions were already handled in Stage 2a.

### Why these designs
- **Why `endpoint` is the key:** a subscription belongs to one browser on one device. One user has many devices; one device can be used by different users over time. `user_id` alone would duplicate rows every time the user clicks Enable.
- **Why the event for "session over":** `apiFetch` is plain JS and cannot call React state. The event lets any page's failed request update the auth context in one place.
- **Why `subscription.toJSON()`:** it already gives `p256dh`/`auth` as base64url strings, the format pywebpush expects. The old manual ArrayBuffer → base64 code is gone.

### Logout and JWT: the honest limit
- Logout deletes the cookies in *this* browser. The tokens themselves stay valid until they expire (access 15 min, refresh 30 days). If someone copied the refresh token, logout does not stop them.
- Options: (1) **short expiry** only — simple, still a 30-day window; (2) **server-side blocklist** of revoked token IDs (`jti`) checked on every request — works, but every request now hits a store, losing the "stateless" benefit; (3) **refresh-token rotation**: store refresh tokens (hashed) in the DB, issue a new one on every refresh and invalidate the old one; logout deletes the row; reuse of an old token signals theft and kills the whole session.
- **Recommendation: (3) rotation**, when we move to Postgres. Access tokens stay stateless (fast), only the refresh path touches the DB (rare), and logout becomes real.

### Edge cases and limits
- Auto-prompt without a click: Chrome may show a quiet prompt; Firefox and Safari usually require a click. The banner button covers this.
- Once "denied", a site cannot ask again; only the user can change it in browser settings.
- If `/me` fails because the server is down, we show "Can't reach the server" rather than logging the user out.
- `API_URL` defaults to `http://localhost:8000`; set `VITE_API_URL` in production. `FRONTEND_URL` is still hard-coded in the backend (Stage 7).
- Clicking a push notification does nothing yet (no `notificationclick` handler in the service worker).

---

## Stage 4 — Modern UI rewrite (2026-11-04)

### What was built
- **Stack:** Tailwind CSS v4 (Vite plugin), shadcn/ui components (Radix based: button, badge, input, skeleton, dropdown-menu), lucide-react icons, framer-motion, TanStack Query, sonner toasts, Geist font (from npm, no font CDN).
- **Design tokens once** in `src/index.css`: colours (oklch), radius, font, category accents. `.dark` overrides the same names, so every component is theme-aware for free.
- **Theme:** dark first, toggle remembered in `localStorage`. A tiny inline script in `index.html` applies it before React loads (no white flash). `useTheme` is a `useSyncExternalStore` store so the toggle and the toast theme always agree.
- **Pages:** landing/login (hero, Google button, feature cards, preview stack), Home (greeting, 3 stat tiles, notification banner, action cards, upcoming deadlines), Dashboard (sticky toolbar with search, category chips, sort; card grid; Load more; skeletons; empty and error states), Chatbot placeholder ("coming soon").
- **Header:** glass, sticky, animated active pill (`layoutId`), user menu with logout. Phones get a bottom tab bar.
- **Backend for the UI:** `/notices` with `limit/offset/category/q/sort` returning `{items, has_more}`; `/stats` for the tiles.

### Why these designs
- **TanStack Query** instead of `useEffect` + `useState`: caching (Home and Dashboard share data), `useInfiniteQuery` for Load more, `keepPreviousData` so old cards stay while a new filter loads (no layout jump), retries skipped for `AuthError`.
- **`queryClient.clear()` on logout:** cached notices would otherwise be visible to the next person using the browser.
- **Offset paging, not cursor** (changed from the proposal): simple and works for both sort orders. Limit: if new notices arrive between pages, items can shift (one shown twice or skipped). Cursor (keyset) paging fixes that but needs a different cursor per sort order.
- **`has_more` via `limit + 1`:** ask for one extra row; if it exists there is another page. No separate COUNT query.
- **`safeLink`:** `apply_link` comes from the LLM reading email text, so it is untrusted. Only `http(s)` URLs become links (blocks `javascript:` links), with `rel="noopener noreferrer"`.
- **Server-side search/filter:** filtering only the loaded page would miss older notices.
- **Blur only on a few surfaces:** `backdrop-filter` on 24+ cards is expensive to paint. Grid cards use a plain translucent `surface`; header, toolbar and panels keep the glass blur.

### Checked (in Chrome)
- Desktop 1536 px: login, home, dashboard (search "siemens", Internship filter, Deadline sort, Load more 12 → 24), light mode, error screen when the backend was down.
- Phone 375 px (iframe): login rendered; home and dashboard have no horizontal page scroll; the filter-chip row scrolls sideways on purpose. Phone screenshots of home/dashboard could not be captured (browser timeouts under low memory), so they were checked by measurement, not by eye.

### Limits
- JS bundle is ~190 kB gzipped (framer-motion + Radix). Route-level code splitting would help.
- `deadlines_next_7_days` counts only verified notices; one deadline field per notice.
- Name comes from the email address, not Google's profile (no extra scope).
- Chatbot page is a placeholder until Stage 6.

---

## Stage 5 — Postgres (Neon) + Alembic (2026-11-05)

### What was built
- `DATABASE_URL` in `.env` picks the database. Set: Postgres (Neon). Not set: the old SQLite file. `normalise_url` turns Neon's `postgresql://` into `postgresql+psycopg://` (psycopg 3 driver).
- Engine on Postgres: `pool_pre_ping=True` and `pool_recycle=300`. Neon suspends an idle database and drops its connections; pre-ping tests a pooled connection before handing it out, so the first query after a pause does not fail.
- **Alembic** owns the schema: `alembic upgrade head` (or `python init_db.py`). `create_db_and_tables()` now only runs on SQLite. First migration `e07289f296d2_initial_schema` was autogenerated from the models.
- **Schema changes:** `token_json` is text (Fernet tokens are ASCII; the old code stored bytes, which Postgres rejects in a text column); all datetimes are `timestamptz`; unique `extractedinfodb.email_id` and `pushsubscriptiondb.endpoint` (the code already relied on both); indexes on `email.user_id` and `pushsubscriptiondb.user_id`.
- **`scripts/copy_sqlite_to_postgres.py`:** one-off copy that keeps ids, converts bytes tokens and naive datetimes, refuses a second run, has `--dry-run`, and resets the Postgres id sequences.
- Tests: `alembic check` proves migrations and models match; copy script tested on an old-schema SQLite file; tests force `DATABASE_URL=sqlite://` so they never touch Neon.

### Why these designs
- **Why Postgres:** SQLite is one file with one writer at a time ("database is locked" when the API and scheduler write together), and serverless hosts have no lasting disk. Postgres is a server: many connections, real concurrency, `timestamptz`, and pgvector for the chatbot.
- **Why Alembic:** `create_all` only creates missing tables; it never changes an existing one. Alembic keeps numbered, reviewable migration files in git, and every database (laptop, Neon, CI) can be brought to the same version. `alembic_version` table records where each DB is.
- **Why `timestamptz`:** stores an exact instant. Reading it back gives an aware UTC datetime, which removes the "naive means UTC" assumption we needed on SQLite.
- **Why keep ids in the copy:** foreign keys (`email.user_id`, `extractedinfodb.email_id`) stay valid without remapping. The price: Postgres sequences do not know about inserted ids, so they must be moved with `setval`, or the next insert collides with id 1.
- **Why the direct (not pooled) Neon URL:** Neon's pooler runs PgBouncer in transaction mode. Our traffic is tiny, and a direct connection avoids prepared-statement and migration quirks.

### Limits
- `user` is a reserved word in Postgres. SQLAlchemy quotes it, but raw SQL needs `"user"`.
- `gmail_message_id` is still unique globally, not per user.
- Neon free tier: the database sleeps when idle, so the first request after a pause is slower (cold start of the DB).
- Tests run on SQLite only; no automated test runs against real Postgres yet.

---

## Stage 5b — Live switch to Neon (2026-12-26)

### What was done
- `DATABASE_URL` set in `.env`; `alembic upgrade head` created the tables on Neon (Postgres 18); the copy script moved 921 rows (1 user, 458 emails, 458 extractions, 4 push subscriptions).
- Verified: every column of every row equals the SQLite original, ids are the same, id sequences are past the max id, and the read routes return 200 on Neon.
- Order: rehearsal on a scratch SQLite file, then a dry run on Neon (insert + rollback), then the real copy in one transaction (all or nothing).

### Bug risk fixed: naive "now" in queries
- `crud.py` compared `timestamptz` columns with a datetime that had no timezone. Postgres reads such a value in the *session* timezone. Neon uses GMT, so results were right, but only by luck. On a server set to IST they would be 5.5 hours off.
- Fix: pass an aware UTC datetime. The session timezone no longer matters.

### Limits
- API calls took about 0.6 to 4.4 s from the laptop (two small samples, not a benchmark). Each query is a network round trip, and `/stats` makes three counts plus the user lookup. Combining the counts into one query would help.
- Email bodies are plain text on Neon's servers. Only the Google tokens are encrypted by our app.
- `tnp_agent.db` is kept as a backup from the switch. It does not receive new data, so going back would lose anything saved after it.

---

## Stage 6a — Chatbot search: embeddings + hybrid retrieval (2026-12-26)

### What was built
- Table `notice_chunk` (migration `b41c7d2f9a10`, enables pgvector): text piece, 384-number vector, model name. No `user_id` column; ownership comes from the email, so the two can never disagree. Deleting an email deletes its chunks (cascade).
- `backend/rag/embedder.py`: `bge-small-en-v1.5` through FastEmbed (ONNX), on our own machine. Loaded on first use.
- `backend/rag/chunking.py`: 800-character pieces, 100 overlap. Every piece starts with subject, company and role.
- `backend/rag/index.py` `embed_missing()`: embeds verified notices that have no vectors. One function covers new mail, retry after failure, backfill and model change. `run_pipeline()` calls it last; a failure there never blocks saving or notifying.
- `backend/rag/search.py`: with search text = vector + keyword search merged; without = a plain SQL filter query ("which internships are open").
- `scripts/embed_notices.py` (backfill) and `scripts/eval_search.py` (measurement).

### Why these designs
- **Subject in every chunk:** most emails are replies such as "PFA the shortlist". Alone they mean nothing.
- **Replies are updates, not duplicates:** 456 notices sit in about 127 subjects, but bodies differ (new deadline, venue, shortlist). So we allow 2 results per thread instead of removing repeats. With a company filter there is no cap.
- **Hybrid search:** vectors catch meaning ("calling pretending to be TNP" finds "fraudulent calls"); keywords catch exact rare words (a city, a company).
- **Reciprocal rank fusion:** adds 1/(60+position) from each list. Cosine and keyword scores are on different scales, so positions are compared, not scores.
- **No vector index:** 684 rows. An exact scan is fast and never misses. HNSW is approximate; worth it at tens of thousands of rows.
- **`user_id` is a function argument, not a filter field:** the LLM will fill `SearchFilters`, so it cannot ask for another user's data.

### Measured (25 answerable questions, labelled before seeing any results)
| Search | right notice first | in top 8 | recall@8 |
|---|---|---|---|
| vector only | 0.80 | 0.92 | 0.82 |
| keyword only | 0.64 | 0.96 | 0.85 |
| hybrid | 0.80 | 0.96 | 0.88 |

### What went wrong and was fixed
- **First hybrid was worse than vector alone** (0.56 vs 0.84 right notice first). Postgres `ts_rank` has no IDF, so "students" counted as much as "Jhansi". Now each matched word scores log(total / notices containing it).
- **Silent truncation:** with 1200-character chunks, 7 went over the model's 512-token limit and lost their ends. The tokenizer hides this because it truncates before counting. Shortlists use about 1.9 characters per token, normal text about 4. Now the longest chunk is 465 tokens.

### Limits
- 25 questions is small: one question is 4 points. Hybrid beats vector on "in top 8" by exactly one question. One person wrote and labelled them, and the IDF fix was chosen after seeing results on the same set.
- **Similarity cannot detect "no answer".** An unrelated question about Google scored 0.73, higher than some correct matches. So a cut-off will not work; the answering LLM must decide "I don't have that".
- Still missed: "work from home or remote roles".
- Saved categories are often wrong, so the internship/placement filter also looks at the subject line. This can let extra notices in.
- A thread is guessed from the subject, because Gmail's thread id is not stored.
- If a deadline was extended, the old email still holds the old date. Date questions use the newest *matching* email, which can be the outdated one.
- Notices that failed validation are not searchable (2 today), the same as on the dashboard.
- Vector and keyword SQL were checked by hand on Neon, not by automated tests. SQLite cannot run them.
- About 28 emails contain other students' names or email addresses. That text is in Neon and will reach the LLM if retrieved. The pipeline already sends it to Groq.
- The model needs memory and a download (tens of MB) on the server. This affects hosting.

---

## Stage 6b — `/chat`: planner, grounded answers, streaming (2026-12-26)

### Flow
```
question -> planner (LLM call 1) -> SearchFilters -> search (Postgres) -> prompt
         -> answer (LLM call 2, streamed as SSE) -> cited numbers -> source cards
```
- `backend/rag/planner.py`: LLM fills `SearchPlan` (topic, company, category, days). Code turns days into exact IST times and builds the filters.
- `backend/rag/chat.py`: builds the prompt, hides addresses, streams events `sources`, `token`, `done` or `error`.
- `backend/api/main.py` `POST /chat`: message up to 500 characters, last 6 turns sent by the browser, nothing saved.
- `scripts/ask.py`: asks real questions from the terminal and prints the plan.

### Why these designs
- **Two LLM calls:** "which internships are open" is a filter, not a similarity search. The first call finds that out.
- **LLM fills fields, code does the rest:** it never writes SQL and never sees or sets `user_id`.
- **SSE, not WebSocket:** data flows one way. Errors after the 200 status has gone out must be sent as an `error` event.
- **Planning and search finish before streaming starts,** so rate limits still give a real 429, and no DB connection is held during the stream.
- **Nothing found = no LLM call:** the reply is fixed text, plus how old the newest notice is and how many notices have no saved deadline.
- **Prompt injection:** emails sit between random per-request markers, the prompt calls them data, and the model has no tools. This lowers the risk; it does not remove it.
- **Addresses hidden in code, before trimming:** a prompt rule could be ignored, a regex cannot. Hiding after trimming could leave half an address. The user's own address stays, so "am I shortlisted" can work.

### What real runs showed (fake-LLM tests had all passed)
- gpt-oss writes citations as full-width brackets, so none matched. Code converts them.
- Tool-calling mode returned 400 whenever the model chose to reply in words. JSON-schema mode fixed normal questions.
- Summaries lost "starts at 3:15" for one company, so company questions now use full email text, newest first.
- The LLM dropped an item from a list. Code now adds back any filter match it did not cite.
- The planner treated "TNP" as a company and added categories nobody asked for. Both are handled in code.
- Extended deadlines: date questions now use the newest deadline in each thread, chosen before the date filter.

### Limits
- Only about 8 different questions were tried on the real LLM. There is no scored answer evaluation yet (planned for the last step).
- Answers can still miss an update. For Barco it gave the corrected start time but did not mention a later notice with a 15 September schedule.
- Wrong extractions carry over: one listed "deadline" is really an event date.
- Newest deadline in a thread wins, even if that email's date is for something else, such as a test.
- Names and phone numbers are NOT hidden and do reach Groq. Coordinators' phone numbers can appear in answers.
- An answer takes about 4 to 13 seconds. No per-user limit on questions, so one user can use up the shared Groq quota, which the pipeline also needs.
- History comes from the browser, so a user can fake it. It only affects their own answers.

---

## Stage 6c — Chat page (2026-12-26)

### What was built
- `src/api.js` `streamChat()`: shares the 401 refresh-and-retry with `apiFetch`, then reads the event stream.
- `src/lib/use-chat.js`: chat state. One item = question + answer + sources + status (thinking, writing, done, stopped, error).
- `src/components/chat/`: `AnswerText`, `SourceCard`, `Exchange`, `Composer`. Page: `src/pages/chatbot.jsx`.
- Suggested questions, stop, try again, new chat, clickable citation numbers that open the source card.

### Why these designs
- **`fetch` + stream reader, not `EventSource`:** EventSource only sends GET, and a question belongs in a POST body.
- **Buffer in the parser:** a network chunk can end in the middle of an event. Only text up to the last blank line is parsed.
- **No raw HTML, no Markdown library:** the answer comes from an LLM that read outside emails. React elements are built by hand, so `<img onerror=...>` shows as plain text. Links in answers stay plain text; only the source card has a checked Apply link.
- **Failed or stopped answers are not sent as history,** so they cannot confuse the next question.
- **Scroll follows the answer only when the reader is already at the bottom.**
- **Screen readers hear "Answer ready" once,** not every word.

### Checked
- Headless Edge with a fake backend and made-up notices, 1366 px and 360 px: welcome, thinking, streamed answer, sources, follow-up history, stop, 429 message, connection cut, new chat, light mode. No sideways page scroll, no console errors, injected HTML did not run.
- Not checked: the page with a real login and real answers (browser extension was not connected), Safari, Firefox, screen readers.

### Limits
- The chat is lost on refresh or when leaving the page.
- Stop hides the rest of the answer, but the question's tokens are already used.
- `field-sizing: content` (input grows with text) needs a recent browser; older ones keep one line and scroll.

---

## Stage 6d — Answer evaluation (2026-12-27)

### What was built
- `scripts/eval_chat.py`: asks 21 real questions through `/chat` and checks answers against facts read from the emails by hand. Checks: right fact, right email cited, says "I don't have that" when it should, no addresses leaked. Saves progress, so a rate limit does not lose the run.
- **Why fixed checks, not an LLM judge:** free, repeatable, and easy to argue about. The price: it only checks the facts we listed, not whether every sentence is true.

### Results
| | First run | After the fix |
|---|---|---|
| All checks | 19/21 | 20/21 |
| Right facts | 14/16 | 15/16 |
| Right email cited | 13/15 | 15/15 |
| Refuses unknown questions | 4/4 | 4/4 (not rerun) |
| No addresses leaked | 1/1 | 1/1 (not rerun) |

- "After the fix" reran only the 2 failed answers. For the rest, planner + search was rechecked (right email found for 14/14), but the answers were not generated again.
- **Report 19/21 as the honest first score.** 20/21 was reached after looking at the failures.

### What failed and why
- "Can I apply for both roles?" and "drives only for girls" returned nothing. The planner read them as "open now" and filtered out every passed deadline. A wrong filter is worse than no filter: it hides the right notice completely.
- Fix: company questions never get the "open" filter, and conditions without a field (city, type of student) must go into the search text. Two new wordings that were not in the set also worked.
- Still failing: "drives only for girls" names one of the two companies.
- `scripts/ask.py` picked a random user once a second account existed. A SELECT without ORDER BY has no guaranteed order.

### Limits
- 21 questions written by one person, some already used while building. This is a smoke test, not proof of accuracy.
- The address test still lists other students' names, only the addresses are hidden.
- The second Google account can log in and sees 0 notices of the first one. Fetching mail for it has not been tested.

---

## Stage 7a — Hosting: what is free, and what we would pay for (2026-12-27)

Nothing is deployed yet. This is the cost thinking. Prices come mostly from third-party pages read in December 2026; check the official pages before quoting them.

### Rule
Use only free services. Know what breaks first, and what we would pay to fix it.

### What we would pay for, and when
| Free limit we hit | Sign that it is time | Paid step | Rough price |
|---|---|---|---|
| Web server sleeps, 512 MB memory | Slow first visit, out-of-memory restarts | Always-on server; more memory costs more | about $7 a month for always-on with 512 MB (Render) |
| Groq daily tokens | "AI service is busy" errors | Pay per token | about $0.15 in / $0.60 out per million tokens |
| Google login limited to listed test users | Real users outside the list | Google verification plus a yearly security review | not priced; the biggest barrier, not the server |

### Example: chat cost per question
- About 6,500 tokens in and 500 out (an estimate, not measured): 6,500 x $0.15/M + 500 x $0.60/M = about **$0.0013**.
- 100 users x 5 questions a day x 30 days = 15,000 questions = about **$20 a month**. So the LLM, not the server, becomes the main cost.

### How we would keep costs down
- **Embeddings run on our own machine:** no cost per email or per question.
- **No separate vector database:** pgvector lives in the Postgres we already have.
- **Fixed limits per question:** at most 9,000 characters of notices and 1,200 output tokens.
- **No LLM answer call when the search finds nothing.**
- **Check mail less often:** every 30 minutes instead of 5 is 6 times fewer runs, and lets the database sleep. The price is later notifications.
- **Next steps if usage grows:** a per-user daily limit, a smaller model for the planner, caching repeated questions, and processing a notice once when many students receive the same email (today it is processed once per user).
- **Budget alerts only warn.** A hard stop needs a spending cap or our own limit.

---

## Stage 7b — Code changes for deployment (2026-12-27)

### What was built
- `backend/config.py`: one place for everything that differs in production. `PUBLIC_URL` alone sets the redirect address, CORS origin and `Secure` cookies.
- The API serves the built website (`website()` in `main.py`), so there is one address.
- `Dockerfile`, `.dockerignore`, `render.yaml`, `.github/workflows/pipeline.yml`, `scripts/run_pipeline.py`. Steps are in `docs/DEPLOY.md`.
- `pipeline_lock()`: a Postgres advisory lock, so two runs never overlap.
- 20 chat questions per user per day (`backend/api/limits.py`).

### Why these designs
- **One address:** login cookies are `SameSite=Lax`. With the site and API on different sites, the browser would not send them on `fetch`. One address avoids `SameSite=None` and CORS.
- **The pipeline runs outside the web server:** a free server sleeps, so a timer inside it would stop. It also keeps the pipeline out of the 512 MB limit.
- **Advisory lock, not a "running" flag in a table:** Postgres frees it when the connection dies. A flag would stay "running" forever after a crash.
- **`.dockerignore` blocks everything and allows a few folders:** a new secret file is safe by default.
- **The model is downloaded while building,** so waking up needs no download.
- **`/healthz` does not touch the database,** or the host's checks would keep Neon awake.
- **Logs show ids and error types only:** a public repo has public job logs. SQL errors hide their values too.
- **A skipped user makes the job red:** GitHub then emails the owner. Otherwise an expired Google login would fail silently.

### Tested
- 96 tests. Production mode on the laptop: pages, files, 401, secure cookie, redirect address, model without internet. The lock on real Neon with two connections.
- **Not tested:** the Docker build, Render, the GitHub job. Memory on Render is an estimate from Windows (about 330 MB).

### Limits
- The chat limit is in memory: it resets whenever the server restarts or sleeps.
- Two runs cannot overlap, but a run killed halfway leaves emails for the next run (that path already exists).
- Two copies of the secrets now exist (Render and GitHub), so a leaked key must be changed in both, plus the laptop.

---

## Stage 7c — Which emails to read: 21-day window + load earlier emails on request (2026-12-27)

### The problem
A new account does not need months of expired notices. Reading them costs LLM quota. But we cannot skip "expired" emails, because the deadline is inside the text and finding it means reading the email.

### What was built
- **21-day window** (`SYNC_WINDOW_DAYS`), checked by Gmail's own search, so older emails are never downloaded. It covers new accounts and long breaks.
- **Asking the user:** when only replies of a recent topic are saved, its newest card asks "Load the earlier emails?". Yes calls `POST /notices/{id}/older`, which searches Gmail by the full heading with no date limit.
- That route makes no LLM call. It saves the emails, and the pipeline's existing "stuck emails" pass processes them on its next run.

### Why these designs
- **21 days, not 7:** 237 of 238 saved deadlines fell within 7 days of the email, but one recruitment process (test, interview, result) can last 2-3 weeks.
- **Ask instead of always fetching:** most old mail is never needed, so the user decides when to spend quota.
- **Reusing the stuck-emails pass:** no new queue and no new status. The web server also stays light (512 MB on the free plan).
- **Heading as the thread id:** Gmail's thread id is not stored. Only words go into the Gmail query, so a strange subject cannot add search operators.

### Limits
- Loaded emails appear after the next pipeline run, not at once.
- After a break of more than 21 days, the emails in between are skipped unless the user loads them by topic.
- A related email with a different heading is not found. "No thanks" is remembered per browser, not per account.
- At most 30 earlier emails per request.

### Future idea: read each email once for everyone
TNP sends the same email to many students, and we pay for the LLM once per student. Sharing one extraction between users (matched by the email's Message-ID header) would cut that cost. It needs care: only share when the content is truly the same, never share personal emails.

---

## Stage 7d — First real pipeline run on Neon: the LLM quota (2026-12-27)

### What happened
- Gmail to Neon worked for both accounts: 100 new emails saved, 8 processed, then 92 failed with `RateLimitError`.
- Groq's response headers show the real limit of this account: **100 requests a day** and 8,000 tokens a minute. Earlier notes used 200,000 tokens a day from third-party pages. The request limit is reached first.
- One email needs 2 requests (classify, then extract or summarise). One chat question also needs 2. So the plan allows about 50 emails **or** questions a day in total.

### The bug
A rate limit counted as a failed attempt. After 3 attempts an email becomes `failed_error` and is never tried again. So a few runs without quota would have lost good emails for ever.

### The fix
- A rate limit stops that user's run. The email keeps its attempts and waits for the next run.
- New emails now go before old waiting ones, so a backlog cannot delay today's notices.
- Lesson: separate "this item is bad" (count it, give up later) from "the service is busy" (pause, blame nothing).

### Limits
- The 92 emails keep the one attempt they lost, so they have 2 left.
- The pipeline and the chatbot share the quota. A backlog can still leave nothing for the chatbot.

---

## Stage 7e — Read each shared email once (2026-12-27)

### What was built
- `reuse_extraction()` in `crud.py`: before calling the LLM, the pipeline looks for the identical email (same subject, body and time) in another account and copies its verified result. The copy still sends its own notification.
- Measured on real data: the 50 new emails in both accounts were all identical, so the second account costs nothing.

### Why these designs
- **Exact match on all three LLM inputs:** same input, so the same answer is valid. One different letter means a fresh LLM call. This is a cache whose key is the full input.
- **Privacy:** a user only ever gets a result for text that is already in their own inbox.
- **Only verified results are copied,** so one bad result does not spread. A wrong but verified one does.
- **No new table or column:** the emails already stored are the cache.

### Effect on scale
- LLM cost now grows with the number of different emails, not with the number of students. 100 students getting the same notice cost 2 requests, not 200.
- Storage still grows per user (each has their own email, extraction and vectors). The next step would be one shared notice table with a link per user.

### Next option (not built)
- One LLM request per email instead of two, by merging classify into extract. It halves the use again, but changes the graph and needs a quality check first.

---

## Stage 7f — First live deployment: what broke (2026-12-29)

- **Works:** the Docker build on Render, `/healthz`, the website, Google login.
- **A space in `PUBLIC_URL`** broke the login address and silently turned off `Secure` cookies.
- **A line break after `GROQ_API_KEY`** in GitHub made every request fail with `APIConnectionError`. The message says "connection", but the real cause was an illegal HTTP header.
- **Fix:** `backend/__init__.py` strips the settings before any module reads them.
- **The same design bug again:** connection errors used up attempts, as rate limits did before. I had fixed one error type, not the whole group. Now every "service or key" error (`LLM_UNAVAILABLE`) pauses that user's run and costs no attempt. Outages and bad keys also turn the job red; a rate limit does not.
- **Limit:** if one email always causes a timeout or a server error, it blocks the emails behind it for that user. The red job is the only signal.
- **Google access expires after 7 days** in "Testing" mode: the second account was skipped with `RefreshError` until it logs in again.
- **GitHub's timer is not reliable:** set to 30 minutes, but the runs we saw were 9-11 hours apart. Urgent notices need a better trigger.

### Two different Groq limits
- The next run read 6 emails and stopped, with 86 of 100 daily requests left. It had hit the **per-minute** limit (8,000 tokens), not the daily one.
- Both limits raise the same `RateLimitError`. The difference is the `retry-after` header: seconds for the minute limit, much longer for the daily one.
- Fix: one shared client (`backend/graph/nodes/llm.py`) with 6 retries. The Groq client obeys `retry-after` up to 60 seconds, so it waits out the minute limit and still gives up on the daily one.
- The job may now take longer, so its time limit went from 25 to 45 minutes. If it is cut off, finished emails are already saved.

---

## Stage 7g — Two bugs found by a third account (2026-12-30)

### 1. The new account stayed empty
- Accounts share one Groq quota and run in order, so the first account used it up. The new account then stopped at its first unread email and never reached the emails it could copy for free.
- Fix: when the LLM is unavailable, the run goes on without it. Emails are still saved, and free copies still go through. The LLM is not asked again in that run for that user.
- Dry run on real data (rolled back): 50 notices after one run, 70 after two, with 0 LLM requests.

### 2. The high-water mark lost emails
- Old design: "fetch everything after the newest saved email". It is only correct if emails are always saved in order.
- "Load earlier emails" broke that. It searched by heading and also saved later replies, so the bookmark jumped from 15 to 22 December and hid the emails in between.
- New design: list the ids of the last 21 days, subtract the saved ids, read what is missing. It costs a few extra list calls, but it repairs gaps by itself.
- Lesson: a bookmark is a hidden assumption about order. A new feature can break it without touching that code. Comparing sets has no such assumption.
- Because order no longer matters, the newest emails are now read first, both new and waiting ones. Old deadlines matter least.

### Limits
- An email that stays unsaved for 21 days leaves the window and is not found any more.
- The quota is not shared fairly between accounts. It works because most emails are identical and copied.
- This replaces the "high-water mark" described in earlier stages.
