# TeleTrans

TeleTrans is a Telegram bot that listens to messages from a configured source channel and forwards translated Arabic messages to a destination channel.

## What it does
- Watches one or more configured source channels
- Detects Arabic text
- Translates it to Hebrew
- Sends the translated message to a destination channel
- Supports media attachments such as photos and documents
- Completes messages missed while the process was offline

## Project structure
- app/ - application logic
- data/ - persistent runtime data such as sessions and config
- tests/ - basic regression tests

## Requirements
- Python 3.13+
- Docker and Docker Compose (recommended)
- Telegram API credentials from https://my.telegram.org

## Local setup
1. Create a virtual environment
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Create a .env file with:
   ```env
   API_ID=your_api_id
   API_HASH=your_api_hash
   PHONE=your_phone_number
   TELEGRAM_SESSION=
   SUPABASE_URL=your_project_url
   BACKFILL_DAYS=2
   TRANSLATION_PROVIDER=azure
   AZURE_TRANSLATOR_KEY=your_secret_key
   AZURE_TRANSLATOR_REGION=global
   AZURE_TRANSLATOR_ENDPOINT=https://api.cognitive.microsofttranslator.com/
   SUPABASE_KEY=your_service_role_key
   ```
4. Configure data/config.json
5. Run the bot:
   ```bash
   python -m app.main
   ```

## Docker setup
Build and run with:
```bash
docker compose up -d
```

The container uses the local data directory for sessions and config.
It exposes `GET /health` on port `10000` by default. The endpoint reports one
of `starting`, `syncing`, `ready`, or `error`. Starting the web service also
starts Telegram and automatically completes any messages after the saved
checkpoints.

Run the Render-compatible web process locally with:

```bash
python -m app.web
```

## Missed-message completion
The bot keeps a separate Telegram message checkpoint for every source channel.
On the first run it starts at the newest existing message. On later runs it
processes every message after the saved checkpoint, from oldest to newest.

`BACKFILL_DAYS` limits recovery after downtime. On startup, the bot skips
messages older than this many days even if the saved checkpoint is older. It
defaults to `2`; set it to `0` to start from the newest existing message.

Without Supabase credentials, checkpoints are stored locally in
`data/checkpoints.json`. For ephemeral hosting such as Render, run
`supabase/migrations/001_channel_checkpoints.sql` in the Supabase SQL editor and
configure `SUPABASE_URL` and a server-side `SUPABASE_KEY` environment variable.
Never expose the service-role key in frontend code or commit it to Git.

## StringSession for ephemeral hosting
When `TELEGRAM_SESSION` is set, the bot uses Telethon's in-memory StringSession
instead of a local SQLite session file. Generate it once from an already
authorized local session:

```bash
python -m app.export_string_session
```

If the existing authorization was revoked, create a completely new one
interactively with `python -m app.export_string_session --new`. Ensure no other
service uses the resulting value until this command has disconnected.

Copy the resulting secret directly into Render's `TELEGRAM_SESSION` environment
variable. Anyone who obtains this value can access the Telegram account, so do
not save it in Git, logs, screenshots, Supabase tables, or frontend code. The bot
fails immediately instead of prompting for a login code if the supplied string
is invalid or expired.

The destination can be configured as a Telegram username, numeric entity, or an
exact dialog title. Title lookup is performed at startup because StringSession
does not persist Telethon's entity cache.

## External server deployment
For a server deployment, prepare the following:
- A Linux server with Docker installed
- A persistent folder for data
- A .env file with your Telegram credentials
- Optional: a reverse proxy if you later expose a web UI

Example deployment flow:
```bash
git clone https://github.com/relzabari/TeleTrans.git
cd TeleTrans
git checkout main
mkdir -p data/sessions
cp .env.example .env
nano .env
sudo docker compose up -d
```

## Important notes
- Keep your Telegram credentials private
- Do not commit .env or session files to GitHub
- The project currently focuses on a single translation workflow and does not yet add multi-channel management

## Testing
Run:
```bash
python -m unittest discover -s tests -v
```
## Optional message archive

The archive is disabled by default. To enable it later, apply
`supabase/migrations/004_message_archive.sql` to the intended Supabase project,
then set `MESSAGE_ARCHIVE_ENABLED=true` alongside the existing server-side
`SUPABASE_URL` and `SUPABASE_KEY` and restart the service. The table is not
available to anonymous or authenticated browser clients.

Check that newly processed messages appear in `public.message_archive` and
continue to arrive in Telegram as before. This does not reset checkpoints or
replay messages already processed. Archive write failures are logged and do
not block Telegram processing or checkpoint advancement; failed writes can
leave gaps and are not replayed automatically. Archive writes have a short
timeout and may add processing latency while enabled.

To roll back, set `MESSAGE_ARCHIVE_ENABLED=false` and restart. Existing archive
rows are retained.

Set `ARCHIVE_GLOSSARY_ENABLED=true` and restart to apply the Arabic-anchored
glossary to new archived translations only (requires the archive flag too).
While enabled, duplicate archive keys are ignored rather than updated, even
when the original row had a failed translation. Telegram posts and keyword
matching continue to use the unmodified translation. Set the glossary flag
to `false` to stop applying it to new rows; this does not undo saved corrections.

## Private archive reader

The public page at `/` and `/reader` shows only a contact link and a collapsed
sign-in form. Reader accounts cannot manage TeleTrans; `/admin` still uses its
separate credentials. Approved readers can read the whole archive, not just
the currently selected channel.

Before deploying:

1. Apply `005_reader_members.sql` after the archive migration. Set
   `SUPABASE_PUBLISHABLE_KEY` and `READER_ACCESS_EMAIL` in Render. Keep the
   existing server-only `SUPABASE_KEY`. Reader cookies require HTTPS.
2. In Supabase Auth, disable **Allow new users to sign up** and set the Site URL
   to the public HTTPS origin of TeleTrans. Configure email delivery for invited
   addresses and verify it before onboarding readers.
3. Set the **Invite user** email template to link to
   `{{ .SiteURL }}/reader#invite={{ .TokenHash }}` (use a Site URL without a
   trailing slash). Set the **Magic link** template to show `{{ .Token }}` as
   the return sign-in code rather than a sign-in link.
4. Invite the user from Supabase **Authentication → Users**. Copy their user
   UUID and grant access in the SQL Editor:

   ```sql
   insert into public.reader_members (user_id) values ('<user UUID>')
   on conflict do nothing;
   ```

   Have the user accept the invitation after the grant is in place. Removing
   their row with `delete from public.reader_members where user_id = '<user UUID>';`
   blocks subsequent protected requests, even with an unexpired cookie.
   Readers sign in again when the session expires.

For Reader management in `/admin`, also apply
`supabase/migrations/006_reader_management.sql`. The panel lists currently
Auth accounts and their Reader access, invites new users and records their grants.
Revoking access removes the grant only. Use the restore button on an existing
account to grant access without a new invitation. If an invitation succeeds but saving
the grant fails, use the reported UUID to add the grant after fixing the
database permissions; do not send a duplicate invitation.

Apply `supabase/migrations/007_reader_access_requests.sql` before deploying
the public access form. The form stores a single request per normalized
email and sends no email. Review pending requests in Admin. Approval sends
an invite and grants archive access; rejection does neither. Requests whose
approval was interrupted or failed may appear as processing or needing
review. Check Supabase Auth and the reader grant before retrying manually.
Existing accounts can be granted access from the reader list without a new invite.

For local checks without starting the Telegram bot or querying Supabase, run
`python -m unittest discover -s tests -p test_reader.py -v`.
