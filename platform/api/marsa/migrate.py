"""Run database migrations once per release: python -m marsa.migrate"""
import logging

from .db import migrate

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("applied:", migrate() or "nothing new")
