"""Восстановление баз из бэкапа.

  python tools/restore.py            — показать список бэкапов
  python tools/restore.py ИМЯ_ФАЙЛА  — восстановить (ОСТАНОВИ боты перед этим!)

Перед восстановлением текущая база сама сохраняется как *.before_restore.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config import BACKUP_DIR, DB_NAME, PAY_DB_NAME  # noqa: E402


def main():
    files = sorted(BACKUP_DIR.glob("*.db"), reverse=True) if BACKUP_DIR.exists() else []
    if len(sys.argv) < 2:
        print("Доступные бэкапы:" if files else "Бэкапов нет.")
        for f in files:
            print("  ", f.name)
        return
    src = BACKUP_DIR / Path(sys.argv[1]).name
    if not src.exists():
        print("Файл не найден в", BACKUP_DIR)
        return
    target = PAY_DB_NAME if "pay" in src.name.lower() else DB_NAME
    if target.exists():
        shutil.copy2(target, str(target) + ".before_restore")
    for ext in ("-wal", "-shm"):
        Path(str(target) + ext).unlink(missing_ok=True)
    shutil.copy2(src, target)
    print(f"Восстановлено: {src.name} → {target}")


if __name__ == "__main__":
    main()
