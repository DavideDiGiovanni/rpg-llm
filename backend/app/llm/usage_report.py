"""`./rpg usage`: what the app spent of the ChatGPT account, by day (UTC), from `.local/logs/chatgpt-usage.jsonl`."""
import argparse
import json
from collections import defaultdict
from pathlib import Path

from app.llm.chatgpt_provider import usage_log_path
from app.paths import REPO_ROOT


COUNTS = ("input_tokens", "cached_tokens", "output_tokens", "reasoning_tokens")


def daily_usage(log: Path, since: str = "") -> dict[str, dict[str, int]]:
    """The calls (all and refused or failed ones) and the tokens of each day, from the first day on or after since."""
    days: dict[str, dict[str, int]] = defaultdict(lambda: dict.fromkeys(("calls", "failed", *COUNTS), 0))
    if not log.is_file():
        return days
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        day = str(record.get("time", ""))[:10]
        if not day or day < since:
            continue
        totals = days[day]
        totals["calls"] += 1
        totals["failed"] += record.get("status") != "completed"
        for name in COUNTS:
            totals[name] += record.get(name) or 0
    return days


def report(days: dict[str, dict[str, int]]) -> str:
    if not days:
        return "No ChatGPT calls recorded."
    header = f"{'day':<11}{'calls':>7}{'failed':>8}{'input':>12}{'cached':>12}{'output':>10}{'reasoning':>11}"
    lines = [header]
    for day in sorted(days):
        totals = days[day]
        lines.append(
            f"{day:<11}{totals['calls']:>7}{totals['failed']:>8}{totals['input_tokens']:>12,}"
            f"{totals['cached_tokens']:>12,}{totals['output_tokens']:>10,}{totals['reasoning_tokens']:>11,}",
        )
    total = {name: sum(day[name] for day in days.values()) for name in ("calls", "failed", *COUNTS)}
    lines.append(
        f"{'total':<11}{total['calls']:>7}{total['failed']:>8}{total['input_tokens']:>12,}"
        f"{total['cached_tokens']:>12,}{total['output_tokens']:>10,}{total['reasoning_tokens']:>11,}",
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--since", default="", help="first day to count, as YYYY-MM-DD")
    arguments = parser.parse_args()
    print(report(daily_usage(usage_log_path(REPO_ROOT), arguments.since)))


if __name__ == "__main__":
    main()
