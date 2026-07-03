#!/usr/bin/env python3
from __future__ import annotations

import csv
import math
from datetime import date, timedelta
from pathlib import Path


STOCKS = [
    ("7203", "サンプル自動車", 2800, 7_000_000, 0.20),
    ("8306", "サンプル銀行", 1300, 13_000_000, 0.15),
    ("9984", "サンプル通信", 7800, 3_000_000, 0.30),
    ("6758", "サンプル電機", 12500, 2_200_000, 0.28),
    ("6501", "サンプル重電", 9500, 2_000_000, 0.35),
    ("8035", "サンプル半導体", 28000, 1_200_000, 0.45),
    ("8058", "サンプル商事", 3100, 4_000_000, 0.18),
    ("9432", "サンプル通信網", 190, 80_000_000, 0.08),
    ("7011", "サンプル機械", 1850, 9_000_000, 0.42),
    ("4063", "サンプル化学", 5200, 1_800_000, 0.24),
    ("9101", "サンプル海運", 4700, 3_500_000, 0.38),
    ("4502", "サンプル医薬", 4100, 2_600_000, 0.16),
    ("6098", "サンプルサービス", 8600, 1_500_000, 0.25),
    ("8766", "サンプル保険", 3200, 3_200_000, 0.20),
    ("1605", "サンプル資源", 2100, 5_500_000, 0.32),
    ("9991", "低流動性サンプル", 420, 20_000, 0.50),
    ("9992", "急騰サンプル", 700, 800_000, 0.90),
    ("9993", "下落サンプル", 1600, 500_000, -0.65),
    ("9994", "安定サンプル", 2500, 650_000, 0.05),
    ("9995", "押し目サンプル", 3600, 1_100_000, 0.36),
    ("9996", "成長サンプル", 4400, 1_400_000, 0.48),
    ("9997", "回復サンプル", 2900, 1_600_000, 0.27),
]


def business_days(start: date, count: int) -> list[date]:
    days = []
    current = start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


def main() -> None:
    output = Path("sample_data/jp_stocks_daily_sample.csv")
    output.parent.mkdir(parents=True, exist_ok=True)
    dates = business_days(date(2025, 1, 6), 140)
    with output.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "code", "name", "open", "high", "low", "close", "volume", "market"])
        for stock_index, (code, name, base_price, base_volume, trend) in enumerate(STOCKS):
            previous_close = float(base_price)
            for day_index, trading_date in enumerate(dates):
                wave = math.sin(day_index / 6 + stock_index) * 0.018
                # 多くの銘柄に直近の適度な押し目を作り、ウォッチリスト出力を確認しやすくします。
                pullback = -0.016 if day_index >= len(dates) - 8 and stock_index % 5 != 1 else 0
                daily_return = trend / 100 + wave / 10 + pullback
                if code == "9992" and day_index == len(dates) - 1:
                    daily_return = 0.32
                close = max(previous_close * (1 + daily_return), 50)
                open_price = previous_close * (1 + wave / 15)
                high = max(open_price, close) * (1.012 + abs(wave) / 3)
                low = min(open_price, close) * (0.988 - abs(wave) / 3)
                volume_factor = 1 + math.sin(day_index / 4 + stock_index) * 0.18
                if day_index == len(dates) - 1 and stock_index % 3 == 0:
                    volume_factor *= 1.8
                volume = max(int(base_volume * volume_factor), 1)
                writer.writerow(
                    [
                        trading_date.isoformat(),
                        code,
                        name,
                        f"{open_price:.2f}",
                        f"{high:.2f}",
                        f"{low:.2f}",
                        f"{close:.2f}",
                        volume,
                        "TSE",
                    ]
                )
                previous_close = close
    print(output)


if __name__ == "__main__":
    main()
