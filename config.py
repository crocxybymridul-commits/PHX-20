import os
from dotenv import load_dotenv
load_dotenv()
BOT_TOKEN=os.getenv("LANDING_BOT_TOKEN","").strip()
ADMIN_ID=int(os.getenv("LANDING_ADMIN_ID","0") or 0)
# Prefer a mounted persistent volume when available (e.g. Railway Volume at /data).
# Preserve existing local data on the first upgrade by copying it into the new volume.
_DEFAULT_DATA_ROOT="/data" if os.path.isdir("/data") else "."
if _DEFAULT_DATA_ROOT=="/data":
    import shutil
    if not os.path.exists("/data/landing_bot.db") and os.path.isfile("landing_bot.db"):
        shutil.copy2("landing_bot.db","/data/landing_bot.db")
    if not os.path.exists("/data/instances") and os.path.isdir("instances"):
        shutil.copytree("instances","/data/instances")
DB_PATH=os.getenv("LANDING_DB_PATH",os.path.join(_DEFAULT_DATA_ROOT,"landing_bot.db"))
INSTANCE_ROOT=os.getenv("INSTANCE_ROOT",os.path.join(_DEFAULT_DATA_ROOT,"instances"))
TEMPLATE_ROOT=os.getenv("TEMPLATE_ROOT","px9v_template")
MASTER_INSTANCE_KEY=os.getenv("MASTER_INSTANCE_KEY","CHANGE_THIS_TO_A_LONG_RANDOM_SECRET")
REVOKE_DELETE_FILES=os.getenv("REVOKE_DELETE_FILES","true").lower() in ("1","true","yes")

# Optional additional landing/father administrators (comma-separated Telegram IDs).
try:
    ADMIN_IDS = list(dict.fromkeys([ADMIN_ID] + [int(x.strip()) for x in os.getenv("LANDING_ADMIN_IDS", "").split(",") if x.strip()]))
except ValueError:
    ADMIN_IDS = [ADMIN_ID]
