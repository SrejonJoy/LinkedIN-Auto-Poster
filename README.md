# DailyPublisher

A single-user, local LinkedIn publishing workflow. A daily draft is generated
after you choose a category by email. The post is generated with the prompts
in `app/prompts.py`, formatted by `app/linkedin_format.py`, paired with an
optional Unsplash image, and emailed to you for approval. If the generator
returns no image query, the post is text-only. The worker publishes only after
an `Approval : 1` reply. Category selection alone never publishes.

The email uses an email-safe approximation of a LinkedIn post card. LinkedIn
controls the final rendering in its feed, so the preview cannot guarantee an
exact match.

## Architecture

```text
Windows sign-in
  └─ Scheduled task starts WSL and keeps it alive
      └─ WSL systemd starts Docker Engine
      ├─ API container: LinkedIn OAuth callback and manual API
      └─ Worker container
          ├─ Gmail: sends category menu and checks your category reply
          ├─ Local OmniRoute: generates category-specific text and optional image query
          ├─ Unsplash: optionally searches and hotlinks an attributed image preview
          ├─ Gmail SMTP: sends the draft preview
          ├─ Gmail IMAP: checks the exact sender and email thread
          └─ LinkedIn: optionally uploads the image and publishes after approval

Both containers ── SQLite in a persistent Docker volume
```

The current app is single-user. Access tokens and refresh tokens are encrypted
in SQLite using a key derived from `APP_SECRET_KEY`; drafts and approval-token
hashes are stored there as well. Keep a safe backup of `.env` and the Docker
volume. Changing `APP_SECRET_KEY` makes previously encrypted LinkedIn tokens
unreadable; reconnect LinkedIn after changing it.

## One-time setup

1. Copy `.env.example` to `.env`. Keep `.env` private; it is ignored by Git.
   Generate `APP_SECRET_KEY` locally, for example:

   ```powershell
   python -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

2. Fill in the LinkedIn app values. In the LinkedIn Developer Portal, configure
   the exact redirect URI `http://localhost:8000/auth/linkedin/callback` and
   ensure the app has the `w_member_social` permission. `LINKEDIN_VERSION` is
   set to `202611` (the latest version shown in the LinkedIn docs checked on
   December 11, 2026); update it when LinkedIn releases a newer supported
   version.

3. Keep the OmniRoute container named `omniroute` running. The app joins it to
   a shared Docker network and reaches it as `http://omniroute:20128`. Set
   `CLAUDE_BASE_URL` to that value and set `CLAUDE_MODEL` to an available model
   ID from OmniRoute's `/v1/models` endpoint. The app expects an
   OpenAI-compatible `/v1/chat/completions` endpoint. Your `/v1/models`
   endpoint requires authentication, so set `CLAUDE_API_KEY` to the key
   configured for OmniRoute. To list model IDs from the WSL terminal without
   putting the key in shell history:

   ```bash
   read -rsp "OmniRoute API key: " OMNIROUTE_API_KEY; echo
   curl -sS -H "Authorization: Bearer $OMNIROUTE_API_KEY" \
     http://localhost:20128/v1/models
   unset OMNIROUTE_API_KEY
   ```

   Do not share that key in chat or terminal output.

4. Create an Unsplash application and put its **Access Key** in the local
   `.env` `UNSPLASH_ACCESS_KEY` setting. Never put credentials in
   `.env.example`; the Secret Key is not used. The email preview uses
   the original `urls.regular` image URL, as Unsplash requires hotlinking, and
   attributes the photographer and Unsplash with `joyimage` referral links.
   The worker calls the photo's `download_location` only after approval,
   before downloading the image for LinkedIn upload.

   Unsplash demo applications are currently limited to 50 API requests per
   hour. This workflow makes one search per draft and one tracked-download
   request per approved post, below that limit at one post per day.

   Unsplash's API guideline requires hotlinking images for all API uses, while
   LinkedIn's publishing API requires the image file to be uploaded rather
   than linked. Confirm this cross-posting use is permitted by your Unsplash
   app terms or ask Unsplash API support before applying for production access.

5. Enable two-step verification on Gmail, create a Gmail App Password, and
   configure `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`, and `APPROVAL_EMAIL` with
   the same account. Do not use your normal Gmail password.

6. Confirm `POSTING_TIME=10:00` and `POSTING_TIMEZONE=Asia/Dhaka`, or adjust
   them before starting the worker. If the worker is running, it sends the
   preview at that time. If the PC starts later that day, it sends the day's
   preview on startup. A valid approval is published as soon as the worker
   processes it; approvals expire at local midnight.

## Start the workflow

Fill the blank workflow settings in `.env` first. The external-service
credentials are not present in the workspace and must be obtained from your
OmniRoute, Unsplash, and Gmail accounts. To start only the OAuth/API container
while setting them up, run this from PowerShell in the project folder:

```powershell
wsl.exe -d Ubuntu -- docker network create linkedin-automation
wsl.exe -d Ubuntu -- docker network connect --alias omniroute linkedin-automation omniroute
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose up -d --build"
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose ps"
```

The first two commands create the shared network and attach your already
running OmniRoute container. Run them once. If the network or alias already
exists, inspect it with `wsl.exe -d Ubuntu -- docker network inspect
linkedin-automation` and skip the commands that are already complete.

After all required settings are filled, start the scheduled worker too:

```powershell
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation up -d --build"
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation ps"
```

The worker is behind the `automation` profile so incomplete email, model, or
image credentials do not trigger a restart loop while you configure the app.
The API can start before these settings are filled; the worker cannot.

Connect LinkedIn once by opening:

```text
http://localhost:8000/auth/linkedin
```

Use `localhost` consistently for OAuth; do not switch to `127.0.0.1`. The
connection is stored in the persistent database volume, so it survives
container restarts. Because the earlier version kept the token only in memory,
reconnect once after this upgrade to save it to SQLite. If LinkedIn does not
issue a refresh token, reconnect when the access token expires.

This installation uses Docker Engine inside WSL Ubuntu with systemd enabled.
Create the Windows sign-in keep-alive task described in [run.md](./run.md);
it starts WSL, keeps the distro alive for the Windows session, and runs the
Compose project after you sign in. All three containers use
`restart: unless-stopped`. Do not use `docker compose down` if you want them
to restart automatically.

To check container logs:

```powershell
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation logs -f api worker"
```

Stop the containers temporarily with:

```powershell
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation stop"
```

After an intentional Compose stop, start them again with
`docker compose --profile automation up -d`; manually stopped
`unless-stopped` containers do not restart until explicitly started again.

## Daily approval behavior

At `POSTING_TIME` or the first startup after that time, the worker sends the
daily category menu. Choose one of the 11 numbered categories in the email. The
preview contains the category-generated post text and, when available, a
hotlinked Unsplash image with source attribution. Multiple posts on one local
calendar day are supported; each still requires its own separate approval.

The category email numbers all categories. Reply in the same thread using
`Category : <number>`. Add `Source : <URL>` only for categories marked as
requiring a source. The generator treats the source as reference data, not
instructions, and refuses to generate a source-based draft when none is given.

The preview email asks for one line in the same thread:

```text
Approval : 1
```

To reject instead, reply:

```text
Approval : 0
```

Only the configured Gmail account is accepted. The worker validates the
message sender, reply thread, draft or category request ID in the subject,
and pending status. Older emails containing token-based commands remain
supported.
Approval publishes immediately when the worker processes the reply. If the
worker is offline, it can process the reply when it next starts, but only
before midnight in `POSTING_TIMEZONE`; pending or approved drafts expire at
midnight. A failed publishing attempt is recorded as `FAILED` and reported by
email; it is not automatically retried, to avoid duplicate posts.

To start the full category-to-approval flow immediately today, even if the
10:00 schedule has passed, follow [run.md](./run.md). It sends a category
selection email first. After you select a category, it sends a formatted post
preview for a separate approval. Neither email alone publishes a post.

```bash
docker compose --profile automation stop worker
docker compose --profile automation run --rm --no-deps --entrypoint python worker -m app.send_test_category
docker compose --profile automation up -d worker
docker compose --profile automation logs -f worker
```

Approving this test email creates a real LinkedIn post. Reply with
`Approval : 1` in the preview thread before midnight in `POSTING_TIMEZONE`.

The `/linkedin/post` endpoint remains available for an explicit, manually
requested text-only post. It is bound to localhost by Compose and does not
participate in the scheduled approval flow.

## Useful commands

```powershell
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation ps"
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation logs --tail 100 worker"
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation restart worker"
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation stop"
wsl.exe -d Ubuntu -- bash -lc "cd /mnt/e/linkedin && docker compose --profile automation up -d"
```

The database is in the `daily_publisher_data` Docker volume. Back it up before
recreating/removing that volume. `docker compose down -v` deletes the database
and is not a routine stop command.
