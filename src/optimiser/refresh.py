"""Download new data, then check it.

Run:  python -m copilot.refresh
"""

import logging

from optimiser import ingest, quality

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ingest.run()
    raise SystemExit(quality.main())
