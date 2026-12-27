"""The one command for Module 1: download new data, clean it, then check it.

Run:  python -m copilot.refresh
"""

import logging

from optimiser import clean, ingest, quality

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ingest.run()
    clean.main([])
    raise SystemExit(quality.main())
