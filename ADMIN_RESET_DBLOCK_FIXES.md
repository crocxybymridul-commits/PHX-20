# Admin, Web Builder, SQLite Lock and Full Reset Fixes

## SQLite / Web Builder save
- Raised SQLite connection wait time and `busy_timeout` to 30 seconds for Father and Son bot databases.
- Kept WAL mode enabled by database initialization.
- Web Builder saves now use an explicit write transaction, rollback on failure, always close the connection, and retry transient SQLite busy/locked errors.
- Newly uploaded media is cleaned up if a configuration save fails.
- Web Builder reads also always close their database connection.

## Admin parity and routing
- The configured Son Bot `PERMANENT_ADMIN` is now recognized as PADMIN, in addition to configured Father Bot operators.
- All registered ADMIN users can use the common Admin panel and `/resetbot` / `/reset` with a confirmation step.
- PADMIN retains the `/padmin` panel and its reset button.
- Added `/dashboard`, `/newadmin`, and `/remadmin` command routes.
- Fixed `/button`, `/menu`, and `/addlink` argument parsing and improved usage/error replies for admin commands.
- Welcome, premium and approval settings saved through Telegram now clear conflicting Web Builder media settings; Web Builder saves clear Telegram command-message overrides. The most recently saved method takes effect.

## Full reset behavior
- Reset clears all rows from every Son Bot application table, including users, payment records, premium/access keys, added admins, statistics and custom settings.
- The database schema and clean starter defaults are recreated (standard starter plans/menu entries and placeholder settings).
- Local `builder_media` uploads and in-memory admin/payment states are cleared.
- Runtime environment credentials and environment-configured PADMIN IDs remain so the bot can continue running. Database-added ADMIN accounts are removed.
- Both button and command reset paths require explicit confirmation.
