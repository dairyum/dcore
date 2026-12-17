# DCORE social integrations

Implemented ideas: 78 (OBS), 79 (Twitch live announcements), 80 (Farcaster only),
81 (Kick), 83 (Telegram Mini App). X integration is outside this implementation.

The code does not provision external accounts, publish casts, subscribe channels,
or activate production bots during installation. Configure the services below,
build the dashboard, restart the relevant processes and sync the Discord command tree.

## Configuration and processes

Use `social.env.example` as a list of **additional** settings. Keep existing keys,
wallet seeds and database credentials in your current environment. The Discord bot,
dashboard, Twitch bot, Telegram bot and social worker must point to the same MongoDB
database. `MONGO_DB` and `MONGO_DB_NAME` must agree if both are set. MongoDB 4.2+
is required for atomic update pipelines; a replica set is not required.

1. Build the dashboard: `cd dashboard` then `npm run build`.
2. Run the existing Discord bot and dashboard as before.
3. Run `python twitch_bot.py` and `python tg.py` for those platforms.
4. Add `python social_worker.py` to your process supervisor. This consumes the
   persistent Farcaster/Kick inbox and reconciles interrupted social transfers.
5. Restart the bot. Command registration runs automatically and retries if Discord is temporarily unavailable.

The services remain inactive when their credentials are missing. The webhook
routes return 503 until configured. Secrets must never be placed in frontend code.

## 78. OBS tips on Twitch

Link Twitch to Discord with the existing `/twitch` flow. A supported Twitch chat
command is now `!tip @recipient 10 BAN`. Recipients are resolved through Twitch's
current user API; both users need existing DCORE wallets. Configure
`TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` for this lookup.

On Discord, use `/social overlay create`. Add the private URL to an OBS **Browser
Source**, width 960, height 320. It has a transparent background, an animated DCORE
alert and a 7.5-second display time. One source displays alerts sequentially.

The URL fragment contains a read-only token; the API receives it in an Authorization
header. The database stores its SHA-256 digest. It only permits reading confirmed
Twitch tips received by that wallet, and exposes no balances or wallet keys.
Creating another URL or using `/social overlay revoke` disables the old URL.
Treat the URL as private; avoid showing it in broadcasts or screenshots.

Polling runs every three seconds. Source initialization starts at the current
server time, so opening OBS does not replay old tips. A disconnect keeps the
in-memory cursor and catches up after reconnecting. Reloading the source begins
a new session and intentionally does not replay earlier tips.

## 79. Twitch live announcements

Register a Twitch developer application and configure its client ID/secret.
An administrator uses `/social live @Streamer #streams`; the member must already
have linked Twitch. Use `/social live_off @Streamer` to disable it.

The Discord cog polls Twitch Helix every two minutes, automatically obtains and
refreshes an app access token, and batches up to 100 IDs per request. A durable
stream-ID claim prevents repeat announcements across reconnects/restarts. It sends
the title, category, viewer count, preview and link, with mentions disabled.
Only server administrators with Manage Server can configure announcements.
The Discord bot needs View Channel, Send Messages and Embed Links in the destination.

If a process stops exactly between claiming and sending an announcement, its
`stream_announcements` record can remain `sending`; inspect it before removing
the claim to permit another attempt. Discord does not offer an idempotency key
for channel messages, so a blind retry could duplicate an already sent message.

Reference: https://dev.twitch.tv/docs/api/reference/#get-streams

## 80. Farcaster

Create a Neynar application and approve a signer for the bot's Farcaster account.
Configure its API key, signer UUID, webhook secret, bot FID and username. In Neynar,
configure a `cast.created` webhook filtered to casts mentioning your bot's FID:

`https://YOUR-DASHBOARD/api/social/farcaster/webhook`

Users run `/social link farcaster <their-numeric-FID>` on Discord, then post the
provided `@dcore link CODE` from that account. Codes expire in 15 minutes, are
single use, are bound to the declared platform ID, and are stored as digests.
Both the sender and the parent-post author must link a DCORE wallet.

Reply to a post with `@dcore tip 10 BAN`. The worker re-fetches both canonical
casts from Neynar, requires an actual mention of the bot's FID, and sends the tip
to the parent author. It never trusts a recipient ID supplied in webhook text.
The bot replies in the same thread with a receipt. The reply uses a stable
Neynar idempotency key. Balances stay in DCORE; this is not an on-chain withdrawal.

Incoming webhooks require an HMAC-SHA512 signature over their raw request body.
The cast hash deduplicates inbox events, and the transfer receipt makes retries
safe. The original command result is stored before publishing a reply.

References:
- https://docs.neynar.com/docs/how-to-verify-the-incoming-webhooks-using-signatures
- https://docs.neynar.com/reference/publish-cast
- https://docs.neynar.com/reference/lookup-cast-by-hash-or-url

## 81. Kick

Create a Kick developer application. Obtain a **user** access token for the bot
account with `chat:write`, `channel:read` and `events:subscribe`; keep it renewed
using the app's OAuth flow. Configure `KICK_ACCESS_TOKEN` and the numeric allowlist
`KICK_CHANNEL_IDS` (comma separated). Chat replies use `type: user` so the token's
bot account can reply in the configured channels.

Configure the app's webhook URL:

`https://YOUR-DASHBOARD/api/social/kick/webhook`

Subscribe the desired broadcasters to `chat.message.sent`, version 1, using Kick's
official Events API/developer portal. The callback must be public HTTPS. The worker
does not subscribe channels implicitly or read private browser cookies.

The dashboard fetches Kick's rotating public key from its official endpoint and
verifies RSA PKCS#1 v1.5/SHA-256 signatures, including message ID, timestamp and raw
body. Events outside the channel allowlist or older than five minutes are rejected.
Only verified numeric sender IDs are used; anonymous senders are ignored.

Commands:
- `!id`: obtain your Kick user ID.
- `/social link kick <ID>` on Discord, then `!link CODE` in Kick chat.
- `!balance` / `!bal`, `!mine`, `!tip @user 10 BAN`, `!help`.
- `!airdrop 10 BAN 1m`, `!join`: same participation flow as Twitch.

Kick requires linked wallets. Tips resolve the current channel slug through Kick's
official API. Mining draws from the existing bot treasury, applies the existing
speed-upgrade cooldown and respects the owner's existing cooldown exemption.
Retries preserve the original randomly chosen reward rather than drawing again.

Kick airdrops reserve funds in a dedicated escrow wallet. Joining is idempotent,
payouts round down at token precision and the remainder returns to the organizer.
Interrupted payouts resume by their receipt IDs, without paying winners twice.
Completed/failed airdrops retain their records as deduplication tombstones.

References:
- https://docs.kick.com/apis/chat
- https://docs.kick.com/apis/channels
- https://github.com/KickEngineering/KickDevDocs/blob/main/events/webhook-security.md
- https://github.com/KickEngineering/KickDevDocs/blob/main/events/subscribe-to-events.md

## 83. Telegram Mini App

Configure the dashboard with the **same** `TELEGRAM_BOT_TOKEN` used by `tg.py`.
Set `TELEGRAM_MINI_APP_URL=https://YOUR-DASHBOARD/telegram`. Configure the HTTPS
domain / Mini App in BotFather as appropriate for your Telegram bot.

Open a private chat with the bot and run `/start`. **Wallet & stats** opens the
new Mini App, showing the authenticated user's tokens, estimated USD value, XP,
level, mining totals, streak and recent transfers. Group menus omit the web_app
button because Telegram only permits it in private bot chats.

The frontend sends Telegram's signed `initData` to the backend. The backend checks
the HMAC, rejects duplicate fields, enforces a one-hour session lifetime, resolves
the wallet by the authenticated Telegram ID, and returns only explicitly allowed
fields. Client-supplied user IDs and `initDataUnsafe` are never trusted. No keys,
seeds, deposit credentials or internal ledger markers appear in the response.
Reopen the Mini App when its session expires. Financial operations remain in the
existing bot commands; this Mini App provides wallet and statistics views.

Reference: https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app

## Recovery and validation

Webhooks acknowledge only after a durable inbox insert. The worker leases jobs,
retries provider outages with backoff, records failures without exposing secrets,
and resumes pending social transfers. Per-wallet operation IDs make each debit
and credit idempotent; do not delete those markers or receipt records during
normal maintenance. Plan coordinated receipt/marker archival before wallets
approach MongoDB's document size limit.

Keep `social_worker.py` running even when using only Twitch/OBS so interrupted
Twitch receipts can reconcile. `social_inbox` states and pending `transactions`
are available for operational inspection. Renew expired Kick credentials through
your configured OAuth client; persistent 401/403 responses remain retryable jobs.

Offline tests cover signatures, authentication, identity binding, event replay,
balance conservation, interrupted transfers, pending reconciliation, OBS access
scoping, Farcaster parent-author payments, Kick mining/airdrops and live-alert
deduplication. These tests use an in-memory Mongo double, not live funds.
Provider registration and end-to-end production delivery require real credentials
and are not exercised by the offline suite.
