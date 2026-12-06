import os
import sys
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

try:
    PERMANENT_ADMIN = int(os.getenv("PERMANENT_ADMIN", "8797858167").strip())
except ValueError:
    print("⚠️ WARNING: Invalid PERMANENT_ADMIN. Using 8797858167.")
    PERMANENT_ADMIN = 8797858167

MAX_REJECT = 3
DB_NAME = os.getenv("DB_NAME", "bot_database.db").strip() or "bot_database.db"

if not BOT_TOKEN:
    print("❌ FATAL ERROR: BOT_TOKEN environment variable is not set or empty!")
    sys.exit(1)

# Kept for backward compatibility. handlers.py refreshes this list from DB.
ADMINS = [PERMANENT_ADMIN]

# Father/landing-bot administrators receive P.ADMIN permissions in every provisioned son bot.
try:
    FATHER_ADMIN_IDS = [int(x.strip()) for x in os.getenv("FATHER_ADMIN_IDS", "").split(",") if x.strip()]
except ValueError:
    FATHER_ADMIN_IDS = []

# Fernet key used only to encrypt per-bot payment credentials at rest.
PAYMENT_ENCRYPTION_KEY = os.getenv("PAYMENT_ENCRYPTION_KEY", "").strip()

FATHER_BOT_WEB_URL = os.getenv('FATHER_BOT_WEB_URL', '').strip().rstrip('/')
FATHER_BUILDER_API_SECRET = os.getenv('FATHER_BUILDER_API_SECRET', '').strip()
PX9_INSTANCE_ID = os.getenv('PX9_INSTANCE_ID', '').strip()
