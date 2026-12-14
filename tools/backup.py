"""Ручной бэкап баз: python tools/backup.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from database.db import backup_all  # noqa: E402

if __name__ == "__main__":
    print("Бэкап создан:", backup_all("manual"))
