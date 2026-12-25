import sys
import os
import threading
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services.ephemeris import calculate_positions, assign_houses


def test_calculate_positions_returns_all_planets():
    positions = calculate_positions(1990, 5, 15, 14.5, lat=50.1109, lon=8.6821)  # Frankfurt
    expected_bodies = {"Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn", "Rahu", "Ketu", "Ascendant"}
    assert expected_bodies.issubset(positions.keys())
    for name, data in positions.items():
        assert 0 <= data["longitude"] < 360
        assert data["sign"] in [
            "Овен", "Телец", "Близнецы", "Рак", "Лев", "Дева",
            "Весы", "Скорпион", "Стрелец", "Козерог", "Водолей", "Рыбы",
        ]


def test_assign_houses():
    positions = calculate_positions(1990, 5, 15, 14.5, lat=50.1109, lon=8.6821)
    houses = assign_houses(positions)
    assert "Ascendant" not in houses  # ascendant не переносится в houses
    for name, data in houses.items():
        assert 1 <= data["house"] <= 12


def test_rahu_ketu_are_opposite():
    positions = calculate_positions(1990, 5, 15, 14.5, lat=50.1109, lon=8.6821)
    diff = abs(positions["Rahu"]["longitude"] - positions["Ketu"]["longitude"])
    assert abs(diff - 180) < 0.01


def test_background_thread_uses_lahiri_ayanamsha():
    # swisseph keeps the ayanamsha per thread: the payment poller and the webhook
    # threads once computed with Fagan/Bradley (about 0.9 degrees off).
    args = (1949, 9, 15, 12.75, 49.49, 31.27)
    results = {}
    worker = threading.Thread(target=lambda: results.update(calculate_positions(*args)))
    worker.start()
    worker.join()

    assert results == calculate_positions(*args)
    # Lahiri sidereal Moon for this moment; Fagan/Bradley would give 57.46
    assert abs(results["Moon"]["longitude"] - 58.34) < 0.05


def test_ascendant_north_of_the_polar_circle():
    positions = calculate_positions(1990, 5, 15, 9.0, lat=68.97, lon=33.09)  # Murmansk
    assert 0 <= positions["Ascendant"]["longitude"] < 360
