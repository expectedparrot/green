from green.special_studies import analyze_gabor_granger, analyze_kano, analyze_turf, analyze_van_westendorp


def test_gabor_granger_curve_and_price_recommendations():
    rows = [
        {"price": price, "purchase": purchase}
        for price, answers in [(10, [1, 1, 1, 1]), (20, [1, 1, 1, 0]), (30, [1, 1, 1, 0]), (40, [1, 0, 0, 0])]
        for purchase in answers
    ]
    result = analyze_gabor_granger(rows)
    assert result["acceptable_price"] == 30
    assert result["revenue_maximizing_price"] == 30


def test_van_westendorp_returns_four_canonical_points():
    rows = [
        {"too_cheap": 10 + i, "bargain": 20 + i, "expensive": 35 + i, "too_expensive": 50 + i}
        for i in range(6)
    ]
    result = analyze_van_westendorp(rows)
    assert set(result["points"]) == {"PMC", "PME", "OPP", "IPP"}
    assert result["inversions"] == 0


def test_kano_classification_and_coefficients():
    rows = [{"feature_id": "offline", "functional": "like", "dysfunctional": "dislike"} for _ in range(5)]
    feature = analyze_kano(rows)["features"][0]
    assert feature["classification"] == "one-dimensional"
    assert feature["satisfaction"] == 1
    assert feature["dissatisfaction"] == -1


def test_turf_finds_incremental_reach_set():
    rows = [
        {"respondent_id": "a", "item_id": "x", "selected": True},
        {"respondent_id": "b", "item_id": "x", "selected": True},
        {"respondent_id": "c", "item_id": "y", "selected": True},
        {"respondent_id": "a", "item_id": "y", "selected": False},
    ]
    result = analyze_turf(rows, 2)
    assert result["best"]["items"] == ["x", "y"]
    assert result["best"]["reach_rate"] == 1
