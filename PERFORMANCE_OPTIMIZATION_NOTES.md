# Performance optimization notes

This update targets the Father Bot and the provisioned Son Bot template.

## Faster response paths
- Callback-query acknowledgements are scheduled immediately in the background so a separate Telegram API round trip does not delay the actual reply.
- Son Bot `/start` now loads welcome-related settings in one SQLite query instead of opening many separate connections.
- Son Bot Premium-menu settings are loaded in one query.
- Plan checkout now reads the plan, UPI ID, and UPI display name in one database round trip.
- QR image generation runs in a worker thread, keeping the async Telegram event loop free.
- The previous menu message is deleted in the background while the QR/premium response is sent.
- Both databases use SQLite WAL mode and a bounded busy timeout; new connections use NORMAL synchronous mode.
- Father Bot list/profile callbacks avoid repeated list queries where the same data is already available.

## Removed code confirmed unused
- The Son Bot's no-op `post_init` callback.
- The legacy Son Bot admin-expiry monitor and its private helper functions. The current startup code explicitly stated this monitor was disabled and never scheduled it.
- The unregistered Son Bot `admin_panel` handler.
- The unregistered/unreferenced Father Bot `buy` and `revoke_help` handlers.
- Unused imports identified during static inspection.

## Preserved behavior
- All handlers registered in the two `main.py` files remain present.
- Existing welcome, menu, plan, QR, screenshot-submission, admin-approval, broadcast, and builder flows remain in place.
- The QR caption continues to show the order reference. It is a display reference only; it is not stored as a payment-record ID and does not implement automatic payment verification.

## Validation
- All project Python files passed `compileall` syntax compilation.
- Son Bot database tests passed for batched settings and plan/UPI checkout reads.
- Father Bot database initialization passed.
- A live Telegram latency benchmark was not possible in this offline build environment; real response time still depends on Telegram API latency and the hosting server/network.
