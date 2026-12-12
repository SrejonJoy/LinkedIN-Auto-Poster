# DailyPublisher run instructions

## What the workflow does

1. At `POSTING_TIME` (`10:00` by default), the worker sends a category menu.
   If the PC starts after that time, it sends the menu on startup.
2. Reply to that email with the category number. For categories marked as
   requiring a source, include its URL as described in the email.
3. DailyPublisher generates the post using `app/prompts.py` and
   `app/draft_generator.py`, applies `app/linkedin_format.py`, and searches
   Unsplash only if the generator returns an image query. It then emails a
   LinkedIn-style preview.
4. Reply to the preview email with `Approval : 1` to publish or
   `Approval : 0` to reject. Approval is separate from category selection.
5. If approved, the worker publishes the post and emails a status update.
   Approval expires at midnight in `POSTING_TIMEZONE` (`Asia/Dhaka` by default).

## One-time startup

1. Confirm WSL Ubuntu has `systemd=true` and Docker Engine enabled as a
   service. This installation uses Docker Engine inside WSL, not Docker
   Desktop's engine.
2. From PowerShell, create a Windows sign-in task to start the WSL project:

   ```powershell
   $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
   $action = New-ScheduledTaskAction `
     -Execute "$env:SystemRoot\System32\wsl.exe" `
     -Argument '-d Ubuntu --exec /bin/bash /mnt/e/linkedin/scripts/start_project_keepalive.sh'
   $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
   $principal = New-ScheduledTaskPrincipal `
     -UserId $user -LogonType Interactive -RunLevel Limited
   $settings = New-ScheduledTaskSettingsSet `
     -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
     -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)
   Register-ScheduledTask `
     -TaskName 'LinkedIn DailyPublisher Startup' `
     -Action $action -Trigger $trigger -Principal $principal `
     -Settings $settings -Description 'Starts WSL Docker and LinkedIn DailyPublisher' `
     -Force
   ```

   This task runs after your Windows user signs in. It starts WSL, waits for
   Docker Engine, ensures the OmniRoute network connection, and runs Compose.
   It then keeps WSL alive for the Windows session; otherwise WSL can stop
   when the startup command exits, taking its Docker Engine and containers
   down with it. The project containers also use Docker's `unless-stopped`
   restart policy.

3. In WSL, from `/mnt/e/linkedin`, start the API and worker once:

   ```bash
   docker compose --profile automation up -d --build
   docker compose --profile automation ps
   ```

4. Check that the worker log reports its schedule and remains running:

   ```bash
   docker compose --profile automation logs -f worker
   ```

The worker and API share the persistent `daily_publisher_data` volume. Do not
run `docker compose down -v`; it deletes the stored LinkedIn connection and
workflow state.

## Daily run

Keep the PC signed in, with WSL, OmniRoute, API, and worker running. At 10:00 the
worker sends the category list. If the machine starts later, the category
email is sent on the first worker cycle that day.

Reply to the category email in the same thread with its number:

```text
Category : 4
```

Add a source line only when the selected category is marked as requiring one:

```text
Category : 2
Source : https://example.com/paper
```

The category reply only chooses the subject. It does not publish. Wait for the
formatted post preview, check the text and optional image, then reply in that email
thread with:

```text
Approval : 1
```

or reject with:

```text
Approval : 0
```

The worker publishes only after approval. It checks Gmail every
`WORKER_POLL_SECONDS` (30 by
default). If the PC is off, start Docker again and the worker processes
same-day replies; selections and approvals expire at local midnight.

## Run the full category flow now for a test

This sends a category-selection email for today, even if the 10:00 schedule
has passed. It refuses to create a duplicate category workflow for the same
day. Run these commands from WSL in `/mnt/e/linkedin`:

```bash
docker compose --profile automation stop worker
docker compose --profile automation run --rm --no-deps --entrypoint python worker -m app.send_test_category
docker compose --profile automation up -d --build worker
docker compose --profile automation logs -f worker
```

Then reply to the category email with its number, wait for the post-preview
email, inspect it, and reply `Approval : 1` if you want to publish.
This is a real LinkedIn post, not a dry run. The database allows multiple
separate drafts on the same date, so today's already-published post remains
unchanged.

## Useful checks

```bash
docker compose --profile automation ps
docker compose --profile automation logs --tail 100 worker
```

In PowerShell, confirm the keep-alive task is running after sign-in:

```powershell
Get-ScheduledTask -TaskName 'LinkedIn DailyPublisher Startup'
Get-ScheduledTaskInfo -TaskName 'LinkedIn DailyPublisher Startup'
wsl.exe --list --running
```

A successful publish is logged by the worker and followed by a
`DailyPublisher` status email. Never paste `.env` values or approval tokens
into chat.

## Retry a failed generation

If OmniRoute or Unsplash was temporarily unavailable, DailyPublisher marks the
category request `FAILED` and sends a status email rather than looping and
repeatedly spending model quota. Once the service is healthy, retry only the
same day's failed category request (the request ID is in the category email):

```bash
docker compose --profile automation run --rm --no-deps --entrypoint python worker -m app.retry_failed_category <request-id>
```

The command refuses requests from another day, requests not marked `FAILED`,
or requests that already have a draft. The worker then generates the preview
again; publishing still requires a separate valid approval reply.
