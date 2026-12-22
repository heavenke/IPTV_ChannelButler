from __future__ import annotations

import argparse
import asyncio
import json

from ..services.channel_merge import merge_channel_duplicates


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Merge smart-matched channel duplicates and resolve programmes by source priority."
    )
    parser.add_argument("--dry-run", action="store_true", help="Report planned merges without writing data")
    args = parser.parse_args()
    result = asyncio.run(merge_channel_duplicates(dry_run=args.dry_run))
    if args.dry_run:
        result["groups"] = len(result.pop("groups", []))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
