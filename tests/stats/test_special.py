import math

import pytest

from kasauti.stats._special import betainc, t_cdf, t_ppf


@pytest.mark.parametrize(
    ("df", "q", "table"),
    [
        (5, 0.975, 2.571),
        (19, 0.975, 2.093),
        (79, 0.975, 1.990),
        (5, 0.95, 2.015),
        (19, 0.95, 1.729),
        (79, 0.95, 1.664),
        (5, 0.995, 4.032),
        (19, 0.995, 2.861),
        (79, 0.995, 2.640),
    ],
)
def test_t_quantiles_match_table_values(df: int, q: float, table: float) -> None:
    # Plan test: Student-t quantiles match table values at 5, 19 and 79 df to three decimals.
    assert round(t_ppf(q, df), 3) == table
    assert round(t_ppf(1 - q, df), 3) == -table


def test_t_cdf_is_symmetric_and_inverts_ppf() -> None:
    assert t_cdf(0.0, 7) == 0.5
    assert math.isclose(t_cdf(1.3, 7) + t_cdf(-1.3, 7), 1.0, abs_tol=1e-12)
    for p in (0.001, 0.2, 0.5, 0.8, 0.999):
        assert math.isclose(t_cdf(t_ppf(p, 12), 12), p, abs_tol=1e-9)


def test_t_cdf_one_df_is_cauchy() -> None:
    assert math.isclose(t_cdf(1.0, 1), 0.75, abs_tol=1e-10)


def test_betainc_known_values() -> None:
    assert betainc(0.0, 2.0, 3.0) == 0.0
    assert betainc(1.0, 2.0, 3.0) == 1.0
    # I_x(1, 1) = x and I_x(a, b) = 1 - I_{1-x}(b, a).
    assert math.isclose(betainc(0.3, 1.0, 1.0), 0.3, abs_tol=1e-12)
    assert math.isclose(betainc(0.5, 2.5, 2.5), 0.5, abs_tol=1e-12)
    assert math.isclose(betainc(0.2, 3.0, 4.0) + betainc(0.8, 4.0, 3.0), 1.0, abs_tol=1e-12)
    # I_x(2, 1) = x^2.
    assert math.isclose(betainc(0.7, 2.0, 1.0), 0.49, abs_tol=1e-12)


@pytest.mark.parametrize(
    ("args", "func"),
    [
        ((1.2, 1.0, 1.0), betainc),
        ((0.5, 0.0, 1.0), betainc),
        ((0.5, 0.0), t_cdf),
        ((0.0, 5.0), t_ppf),
        ((1.0, 5.0), t_ppf),
    ],
)
def test_special_functions_reject_bad_input(args: tuple[float, ...], func: object) -> None:
    assert callable(func)
    with pytest.raises(ValueError, match="must"):
        func(*args)


def test_t_converges_for_very_large_df() -> None:
    # As df grows the t distribution tends to the standard normal.
    assert math.isclose(t_ppf(0.975, 1e6), 1.95996, abs_tol=1e-4)
    assert math.isclose(t_cdf(1.959964, 1e8), 0.975, abs_tol=1e-6)
