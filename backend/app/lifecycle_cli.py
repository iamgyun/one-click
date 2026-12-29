"""Local operator recovery; never accepts VM paths or commands."""

import argparse
import time

from app.config import Settings
from app.database import build_engine
from app.lifecycle import request_retry


def main() -> None:
    parser = argparse.ArgumentParser(description="Queue a reset after fixing an ERROR state.")
    parser.add_argument("action", choices=["retry-reset"])
    parser.parse_args()
    settings = Settings()
    if not settings.lifecycle_enabled:
        parser.error("Enable lifecycle management before requesting recovery.")
    engine = build_engine(settings)
    try:
        request_retry(engine, settings, int(time.time()))
        print("Reset queued. The running lifecycle worker will process it.")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
