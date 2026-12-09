"""Reprocess a local capture and queue corrections; run with collector stopped."""

import argparse
from pathlib import Path

from .collector import Processor
from .demo import recorded
from .protocol import PacketError
from .storage import CaptureStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--data-dir", type=Path, default=Path("data/collector"))
    parser.add_argument("--driver", default="Player")
    args = parser.parse_args()
    store = CaptureStore(args.data_dir / "capture.sqlite3")
    rejected = 0
    try:
        processor = Processor(store, args.driver)
        for _, data in recorded(args.recording):
            try:
                processor.process(data)
            except PacketError:
                rejected += 1
        removed = store.remove_zero_session()
        print(f"Reprocessed capture; removed {removed} session-zero groups; "
              f"rejected {rejected} packets; {store.pending_count()} events queued. "
              "Start the collector to deliver corrections.")
    finally:
        store.close()


if __name__ == "__main__":
    main()
