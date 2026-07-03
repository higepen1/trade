#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path

from research_ab_candidates import generate_observations, has_flag, write_report, write_results


INPUT = Path("data/jp_stocks_daily_yfinance_top500.csv")
REPORT = Path("output/ab_candidate_research_top500_report.md")
RESULTS = Path("output/ab_candidate_research_top500_results.csv")


def main() -> None:
    observations, metadata = generate_observations(INPUT, 20)
    write_results(RESULTS, observations)
    write_report(REPORT, observations, metadata, RESULTS)
    a_count = sum(1 for item in observations if has_flag(item, "A"))
    a_prime_count = sum(1 for item in observations if has_flag(item, "A'"))
    b_count = sum(1 for item in observations if has_flag(item, "B1") or has_flag(item, "B2"))
    print(f"使用データ期間: {metadata['data_start']} - {metadata['data_end']}")
    print(f"対象銘柄数: {metadata['code_count']}")
    print(f"観測点数: {len(observations)}")
    print(f"A候補件数: {a_count}")
    print(f"A'候補件数: {a_prime_count}")
    print(f"B候補件数: {b_count}")
    print(f"出力しました: {REPORT}")
    print(f"出力しました: {RESULTS}")


if __name__ == "__main__":
    main()
