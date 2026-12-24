"""Автопарк с историей: 500 машин и 200 000 поездок за полгода (Т4.Б3.3). Готовый.

    python tools/seed_fleet.py                       в проверочный стенд zhurnal_proverka
    python tools/seed_fleet.py --trips 1000          поменьше

Все строки создает сама база одним запросом, поэтому хватает нескольких секунд. Смена начинается у многих машин в одну
и ту же минуту, и у поездок бывает одинаковое время начала. Так же происходит и в настоящем автопарке.
"""

import argparse
import subprocess
import time

SQL = """
INSERT INTO trips.cars (plate, model)
SELECT 'П' || lpad(n::text, 5, '0'), 'ГАЗель' FROM generate_series(1, 500) n ON CONFLICT (plate) DO NOTHING;

WITH fleet AS (SELECT array_agg(id) AS ids FROM trips.cars WHERE plate LIKE 'П%')
INSERT INTO trips.trips (car_id, status, started_at, finished_at, distance_km, note)
SELECT ids[1 + (n::bigint * 7919) % array_length(ids, 1)],
       CASE WHEN n % 50 = 0 THEN 'cancelled' ELSE 'finished' END,
       began, began + interval '40 minutes',
       CASE WHEN n % 50 = 0 THEN NULL ELSE round((5 + (n::bigint * 104729 % 9000) / 100.0)::numeric, 2) END,
       CASE WHEN n % 9 = 0 THEN 'ночная смена' ELSE '' END
FROM fleet, generate_series(1, {trips}) n,
     LATERAL (SELECT date_trunc('minute', now()) - (n / 3) * interval '4 minutes' AS began) shift;

ANALYZE trips.trips;
"""


def seed(run, trips: int = 200_000) -> float:
    """run – функция, которая выполняет SQL. Возвращает, сколько секунд это заняло."""
    began = time.perf_counter()
    run(SQL.replace("{trips}", str(int(trips))))
    return time.perf_counter() - began


def stand_sql(project: str):
    """Выполняет SQL в базе стенда Docker Compose."""
    def run(sql: str) -> None:
        subprocess.run(["docker", "compose", "-p", project, "exec", "-T", "db", "psql", "-q", "-v", "ON_ERROR_STOP=1",
                        "-U", "zhurnal", "-d", "zhurnal"], input=sql, text=True, encoding="utf-8", check=True)
    return run


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--trips", type=int, default=200_000)
    parser.add_argument("--project", default="zhurnal_proverka")
    args = parser.parse_args()
    print(f"поездок: {args.trips}, секунд: {seed(stand_sql(args.project), args.trips):.1f}".replace(".", ","))
