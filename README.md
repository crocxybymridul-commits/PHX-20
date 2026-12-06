# PX9V Landing Provisioner — updated template

This package contains a Telegram landing/store bot that provisions isolated PX9V bot instances from the supplied `9V-main.zip` template.

## Landing flow

`/start` → **BUY NEW BOT** → send access/create key → send customer bot token → send Admin ID → bot is provisioned and started.

If the access key was created with Premium enabled, the new PX9V instance receives a one-time PX9V-compatible Premium Key. The key uses the same `premium_keys` schema and redemption flow as the supplied PX9V source.

## Admin

`/admin` opens the landing admin panel.

**CREATE TOKEN** asks for:
1. USER / bot-creation count
2. Whether a Premium Key should be included
3. Premium KEY USER limit
4. Premium KEY REVENUE limit
5. Premium KEY TIME in days

The access key can therefore provision exactly the configured number of customer bots.

## Revoke

A customer can revoke their own bot with:

- `/revoke @botusername`
- `/revoke ACCESS_TOKEN`

Revoking an access token also revokes/stops every bot created from that access token.

The landing admin can revoke any bot/token.

## Important environment variables

```text
LANDING_BOT_TOKEN=...
LANDING_ADMIN_ID=...
LANDING_DB_PATH=/data/landing_bot.db
INSTANCE_ROOT=/data/instances
TEMPLATE_ROOT=px9v_template
MASTER_INSTANCE_KEY=<44-character URL-safe Fernet key>
REVOKE_DELETE_FILES=true
```

Generate `MASTER_INSTANCE_KEY` without installing cryptography on the phone:

```bash
python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

## Railway

Add a Railway Volume mounted at `/data`. This keeps the landing DB and customer bot instances across redeployments.

Start command:

```text
python main.py
```

## PX9V template / QR handling

The customer bot template is the newly supplied `9V-main.zip`, not the previous template.

Its `requirements.txt` includes `qrcode[pil]>=8.0`. Additionally, the QR code handler has an HTTP QR fallback, so the customer bot does not show the old `QR module is missing on the server` error merely because the optional local QR package is unavailable.


## New son-bot permissions and themes

- Every ID in `LANDING_ADMIN_ID` and optional `LANDING_ADMIN_IDS` is passed into each provisioned Son Bot as `FATHER_ADMIN_IDS` and is treated as PADMIN.
- The customer-selected Son Bot admin is an ADMIN, and added ADMIN IDs share equal permissions. PADMIN is the Father Bot owner role with reset access.
- Son-bot `/admin` includes **CHANGE THEME**, **WELCOME VIDEOS**, and **RESTRICT BOT**.
- Theme 1 preserves the existing layout. Themes 2 and 3 show every premium plan directly on the main menu, one button per row, followed by menu buttons in pairs (Menu 1 | Menu 2, then Menu 3, etc.).
- Theme 3 additionally sends up to five admin-configured welcome videos as one Telegram media album, followed by the saved welcome message and its main-menu buttons. Configure them from `/admin` → **WELCOME VIDEOS**. Send videos one by one, then press **DONE**. **CLEAR ALL** removes the saved list.
- `/buttoncolor [ID] [R/G/B]` controls premium-button colors in the currently selected theme; `/menucolor [ID] [R/G/B]` controls menu-button colors.

## Protected content limitation

**RESTRICT BOT** applies Telegram's `protect_content` flag to newly sent/copied bot content while enabled, including welcome albums, welcome copies, premium menus, QR images, and broadcast copies. The toggle takes effect immediately for supported sends; previously sent messages are not retroactively protected. Telegram bots cannot prevent screenshots, screen recordings, or external capture.


## Message auto-delete timers

- Theme 3 welcome videos (single video or every item in the welcome-video album) are scheduled for deletion 20 seconds after delivery. The welcome text/message is not deleted by this timer.
- The configured approved-content message sent after a manual admin approval is scheduled for deletion after 6 hours. The payment receipt text sent separately is not included in that deletion timer.

## Automatic payment verification status

Manual admin approval remains the active payment-verification flow in this build. Automatic verification is not enabled yet: the correct provider integration depends on the merchant product and its official API credentials/documentation. Do not use unofficial/private dashboard endpoints or share merchant secrets in chat.


## Approved-payment announcements

- After a payment changes from `pending` to `approved` for the first time, the bot sends the approved-payment record (including the submitted screenshot when available) to every distinct admin log channel configured with `/addlogchnl`.
- The same approval event is broadcast to registered live users as a photo/caption (or text if no screenshot exists), with the exact `main_menu()` keyboard used by `/start` beneath it. That keyboard includes the configured premium-price buttons and the normal menu buttons.
- Repeated approval clicks do not repeat the log or user broadcast because the database approval transition is conditional on `status='pending'`.
- Users who have blocked the bot are marked inactive for future broadcasts. The broadcast is rate-limited to avoid sending too quickly.


## Telegram Paytm credential wizard (secure-storage preparation)

- Son-bot Admin Panel includes **PAYMENT GATEWAY** → **SETUP PAYTM**.
- The wizard accepts MID, Merchant Key, Website Name (use `DEFAULT` if that is what Paytm assigned), and TEST/PRODUCTION environment.
- It only runs in the admin's private chat. Secret messages are deleted on a best-effort basis, never echoed, and the credential bundle is encrypted with Fernet before it is stored in that bot's SQLite settings.
- Each provisioned bot receives a distinct encryption key derived from the landing `MASTER_INSTANCE_KEY` and its instance ID at process start. The derived key is not written to the customer bot `.env`. Keep `MASTER_INSTANCE_KEY` private and backed up: losing it makes encrypted credentials unreadable.
- Removing credentials deletes the encrypted bundle. If a key may have been exposed, rotate/regenerate it in Paytm too.
- **Important limitation:** Telegram messages are not a secure secrets vault. Message deletion is best-effort; chat history, notifications, device backups, Telegram infrastructure, process memory, and server backups may retain data. A secure HTTPS credential form is safer.
- This wizard only stores credentials securely. Automatic payment verification remains OFF until the merchant's exact Paytm product/API, order creation, status query, checksum/signature verification, callback/webhook validation, and production activation are implemented and tested. Do not treat a redirect or screenshot as proof of payment.

## Father Bot profiles, premium slots, and support (V6 update)

- `/start` creates/updates a persistent user profile (Telegram ID, name, username, registration and last-seen timestamps) and displays the new menu: **MY PROFILE**, **MY BOT**, **REMOVE BOT**, **REDEEM KEY**, **CREATE NEW BOT**, and **CONTACT**.
- `/redeem KEY` or the REDEEM KEY button activates a premium subscription key. Premium keys are created from `/admin` → **CREATE PREMIUM KEY** and have a plan name, redeemable-user count, bots per user, duration in days, and price.
- While a subscription is active, **CREATE NEW BOT** checks the user's bot-slot limit. A removed bot frees one slot; removing a bot does not remove the premium plan. The existing legacy access-key creation flow remains available for compatibility.
- **REMOVE BOT** offers the user's active bot list and requires confirmation before revoking. `/remove @botusername` (or bot record ID) also works. `/revoke` remains as a legacy command.
- **CONTACT** accepts one text/media submission, copies it to configured Father Bot admins, includes user profile/subscription information, and provides **REPLY TO USER**. A per-user five-minute cooldown limits repeat submissions.
- Admin panel includes **CREATE PREMIUM KEY**, **CHECK ELITE USER**, **REMOVE PREMIUM**, **ADD PREMIUM**, **USERS**, **PREMIUM USERS**, **ALL BOTS**, support guidance, legacy token generation, and statistics. `/removep USER_ID` revokes a user's premium subscription and notifies them.
- Premium keys are stored as SHA-256 hashes. Subscription expiry and redemption history are persisted in SQLite.



## Father Admin Web Control Panel (new)

An owner dashboard can run alongside Telegram polling. It is disabled unless `FATHER_WEB_PASSWORD` is set. Configure these Railway variables:

```text
FATHER_WEB_USERNAME=ADMIN
FATHER_WEB_PASSWORD=<long-random-password-at-least-12-characters>
FATHER_WEB_SECRET=<long-random-random-secret>
FATHER_WEB_URL=https://<your-generated-railway-domain>
FATHER_BUILDER_API_SECRET=<optional; otherwise MASTER_INSTANCE_KEY is used>
PORT=<Railway-provided-port>
```

Railway routes HTTPS traffic to the service port. The web panel is served on `0.0.0.0:$PORT`; open the generated Railway domain and log in. The panel includes aggregated Son Bot overview statistics, bot instances, premium keys, active premium subscriptions, key creation/deactivation, premium removal, login changes, and bot revocation. Tokens and merchant credentials are not displayed.

**Security:** use a unique password, keep `FATHER_WEB_SECRET` private and stable, and use a Railway HTTPS domain. Do not expose the panel on a public non-HTTPS server. This password-based panel is an initial owner dashboard; Telegram Login/OAuth and a persistent audit log are not included in this build.

## Per-Son-Bot Web Setup Builder

Each provisioned bot uses a separate builder route and password. The five-minute password is one-time; the Builder session lasts up to 30 minutes. Builder settings include dashboard metrics, theme, welcome text/media URL and delete timer, Theme-1 premium message, plans, menu buttons and colors, approval media/text, proof/log channel and note, UPI, content protection, and secure gateway credential storage. Media URL fields require direct/public URLs that Telegram can fetch. Gateway credentials are encrypted per bot and are not displayed after save.

The Builder does not implement automatic payment verification. Gateway credential storage alone is not proof of payment; manual approval remains the active verification workflow.


## PX-9 Admin-role and Web Builder update (V8)

- Son Bot **ADMIN** accounts are equal-power: the host Admin and added Admin IDs can use the same operational Admin panel. Legacy admin-premium time/user/revenue limits no longer gate ADMIN access.
- Father Bot administrators passed into each Son Bot are **PADMIN**; `/padmin` opens the full Admin panel plus the reset control. The RESET action remains PADMIN-only and preserves user/payment records while restoring configurable bot settings.
- The Son Bot Admin menu now includes Database, AddData, New Admin, Remove Admin, and Save Logs. Added admins share permissions.
- Father PADMIN web dashboard now aggregates bot users, approved orders/revenue and India-local (IST) today revenue from active Son Bot databases; bot list is sorted by user count. Premium key creation displays the full key at creation, and keys can be activated/deactivated. Premium user removal remains available.
- Father PADMIN web credentials can be changed in the Login section; `/admin` in Father Bot includes **RESET PADMIN WEB LOGIN** to generate recovery credentials. Configure `FATHER_WEB_URL` with the Railway HTTPS domain.
- Son Bot setup offers WEBPAGE, BUTTON, RESET PASS and CONTACT when configuration is incomplete. WEBPAGE/RESET PASS requests a bot-specific, single-use password valid for 5 minutes from Father PADMIN's Builder service.
- Builder sections include dashboard statistics, themes, welcome text/photo/video URL and auto-delete timer, Theme-1 premium message media/text, up to six initial premium/menu rows with add/remove, colors, approval media/text, proof channel/note, UPI, protection, and one-time password rotation. Settings are written to that bot's database.
- Additional Railway variable recommended: `FATHER_WEB_URL=https://<your-generated-domain>`; optionally set `FATHER_BUILDER_API_SECRET` (otherwise the private `MASTER_INSTANCE_KEY` is used as the API secret). Do not share these secrets.
- The web builder's custom media fields accept publicly reachable Telegram-fetchable URLs; Telegram file-ID workflows remain supported. Gateway credentials remain encrypted and are not displayed in the web page.

**Verification limits:** Python syntax checks and ZIP integrity checks can be run locally. Flask/Waitress browser-route testing is not available in the current environment because those packages are not installed; configure the Railway HTTPS domain and review runtime logs after deployment.

## Railway start configuration

This release includes `Procfile` and `railway.toml` with `python main.py` as the start command and `/health` as the health-check route. In Railway, confirm the service root is `V2-main`, the required environment variables are present, and the generated HTTPS domain is attached to the service.

## Son Bot Builder media uploads and Aurora Glass UI (V8 update)

- The Builder uses the Classic Aurora Glass palette (midnight purple base, violet/pink/sky glows, frosted panels, rounded cards, reduced-motion support).
- Builder login and Father PADMIN login include **HEXAZONE PANEL** and **Powered by Hexazonexhere** branding.
- Welcome, Set Premium (Theme 1), and Approval Media now accept direct image/video uploads; no media URL is required.
- Welcome supports up to **7 uploaded videos** in a separate video album, plus one welcome image/video. Each uploaded file is limited to **20 MB** and the form request limit is **200 MB**.
- Uploaded media is stored in the Son Bot instance folder and the bot sends those local files. To keep uploaded media across Railway redeploys, mount a persistent Railway Volume at the `INSTANCE_ROOT` path used by this deployment.
- `/admin` opens setup choices with colored buttons before setup is complete; after setup it opens the setup choices together with the regular ADMIN controls.


## Unified Father PADMIN Chat Center (added)

- Contact messages from Son Bot menu buttons whose label contains `CONTACT` are forwarded to the Father service's shared inbox.
- Open Father PADMIN → **CHAT INBOX · ALL SON BOTS** in Telegram, or sign in to the Father Webpage and open **Unified Chat Center**.
- Replies from the web panel are sent through the matching Son Bot; the web panel supports text and uploaded photo/video/document/audio replies. Telegram PADMIN inbox supports text replies.
- The shared chat tables are added with `CREATE TABLE IF NOT EXISTS`; existing Father database tables and records are not replaced. Keep the Father database on its existing persistent Railway volume.
- Auto-delete is configured in the Webpage Chat Center in hours (`0` means never). It deletes stored chat text and Telegram file references from the Father database; it does not delete messages from users' Telegram conversations or remove Telegram-hosted media.
- Provisioned Son Bots receive `FATHER_BOT_WEB_URL`, `FATHER_BUILDER_API_SECRET`, and `PX9_INSTANCE_ID` from the Father process environment. Ensure the Father URL and shared secret are set in Railway before using Contact.
- The Webpage refreshes the Chat Center every 15 seconds while its `#chat` section is selected.

- Father PADMIN includes **Broadcast All Son Bots** in Telegram admin panel (`/broadcastall`) and the Father Webpage. This release supports plain-text announcements up to Telegram's 4096-character message limit and reports attempted/sent/failed recipients. It targets users recorded in each running Son Bot's `users` table.


## V17.1 maintenance update

- Father PADMIN cross-Son-Bot broadcasts now use bounded concurrent delivery and run outside the Telegram event loop; outgoing broadcast messages carry a `🔊 BROADCAST` header.
- The PADMIN chat center supports Telegram-side media replies as well as the existing web chat reply workflow and chat auto-delete setting.
- Web Builder media paths are now absolute per-instance paths. Existing relative media paths are normalized when the Builder reads a bot's settings, fixing uploads that the Son Bot could not locate from its own working directory.
- UPI QR payloads use `BUTTONX1`, `BUTTONX2`, etc. as the payee name (`pn`); QR captions show the UPI ID and configured UPI Name. QR messages are unprotected and auto-delete after 3 minutes.
- The Son Bot `CONTACT` menu button opens the Father Bot support conversation rather than an external URL.
- Added `webpanel.py` compatibility entry point because `main.py` imports that module while the panel implementation is in `webpage.py`.

Existing user/payment records and bot databases are preserved. The update only normalizes legacy Builder media-path settings when needed.


## Full Father Bot migration (ALL DATA / DATA IMPORT)

- The Father PADMIN web dashboard now includes **ALL DATA** and **DATA IMPORT**.
- ALL DATA creates one encrypted `.pxbackup` archive containing the Father Bot SQLite database and every Son Bot instance folder. This includes encrypted Son Bot tokens in the Father database, Son Bot databases (users, payments, plans and dashboard source data), local builder media, UPI/payment configuration and other instance files.
- DATA IMPORT accepts only a backup created by this build. It replaces the current Father Bot database and Son Bot instance tree, updates stored instance paths, and relaunches bots whose saved status is `RUNNING`.
- **Migration requirements:** set the same `MASTER_INSTANCE_KEY` on the destination host; it is required to decrypt Father Bot tokens and Son Bot encrypted payment credentials. Also configure the same `LANDING_ADMIN_ID`, `LANDING_ADMIN_IDS`, `FATHER_WEB_PASSWORD`, `FATHER_WEB_SECRET`, `LANDING_BOT_TOKEN`, and other required deployment secrets on the destination host. The admin IDs are deployment environment settings and must be copied separately; they are not changed by importing the archive.
- Attach a persistent Railway Volume mounted at `/data`. When `/data` exists and explicit paths are not configured, the app now defaults its Father database and Son Bot instances to `/data/landing_bot.db` and `/data/instances`. If no persistent volume is mounted, redeploys can still erase local container files.
- Keep `.pxbackup` files private: they contain the complete bot data set. Do not upload them to public storage. Retain the same master key in a secure password manager; losing it makes encrypted bot tokens and payment credentials unrecoverable.
- Import stops currently running Son Bot processes and replaces their data. Take an ALL DATA backup first. The archive upload limit is 700 MB in this web panel.
- Telegram's cloud Bot API imposes smaller delivery limits than the web upload form previously advertised: this builder now rejects images larger than 10 MB and videos larger than 50 MB with a clear error rather than saving media that the Son Bot cannot deliver.
