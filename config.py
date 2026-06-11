import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
ACCESS_KEY = os.getenv("ACCESS_KEY", "")
DATABASE_PATH = os.getenv("DATABASE_PATH", "travel_wallet.db")
