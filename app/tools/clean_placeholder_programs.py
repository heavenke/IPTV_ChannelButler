from __future__ import annotations

import argparse
import asyncio
import json
from collections import Counter

from sqlalchemy import delete, select

from ..collectors.base import is_placeholder_title
from ..database import SessionLocal
from ..models import Program


async def clean_placeholder_programs(
    *,
    dry_run: bool = False,
    source_id: int | None = None,
) -> dict:
    async with SessionLocal() as session:
        query = select(Program.id, Program.title)
        if source_id is not None:
            query = query.where(Program.source_id == source_id)
        rows = (await session.execute(query)).all()
        ids: list[int] = []
        titles: Counter[str] = Counter()
        for program_id, title in rows:
            if is_placeholder_title(title):
                ids.append(program_id)
                titles[title] += 1

        if ids and not dry_run:
            for start in range(0, len(ids), 500):
                await session.execute(
                    delete(Program).where(Program.id.in_(ids[start : start + 500]))
                )
            await session.commit()

        return {
            "dry_run": dry_run,
            "programs_scanned": len(rows),
            "matched": len(ids),
            "deleted": 0 if dry_run else len(ids),
            "titles": titles.most_common(30),
        }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Delete placeholder programme rows that are not real schedule data."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report placeholder rows without deleting them",
    )
    parser.add_argument(
        "--source-id",
        type=int,
        default=None,
        help="Limit cleanup to one source id",
    )
    args = parser.parse_args()
    result = asyncio.run(
        clean_placeholder_programs(dry_run=args.dry_run, source_id=args.source_id)
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
