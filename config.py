import os

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

# ID владельцев из переменной Railway: ADMIN_IDS=123456789,987654321
OWNER_IDS = {
    int(x)
    for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",")
    if x.lstrip("-").isdigit()
}

CRYPTOBOT_TOKEN = os.getenv("CRYPTOBOT_TOKEN", "").strip()

# Для сохранения данных между деплоями подключите Railway Volume в /data
# и поставьте DB_PATH=/data/bot.db
DB_PATH = os.getenv("DB_PATH", "data/bot.db")
