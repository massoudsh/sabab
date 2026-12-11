"""مهاجرت صریح داده‌های pickle قدیمی به Parquet/SQLite.

اجرا: ``PYTHONPATH=backend python -m migrate``
خواندن pickle هرگز خودکار انجام نمی‌شود؛ این فرمان را فقط اپراتور روی داده‌های
مورد اعتماد اجرا می‌کند.
"""
from app import datastore


def main() -> None:
    migrated = datastore.migrate_legacy_pickles()
    print(f"migrated={migrated}")


if __name__ == "__main__":
    main()
