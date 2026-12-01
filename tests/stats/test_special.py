import math

import pytest

from kasauti.stats import _special as special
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


def test_t_ppf_is_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    # Counted, not timed: t_cdf evaluations per quantile. Newton needs about 17 on
    # average here; bisection to full precision needs 60 or more.
    calls = 0
    real = special.t_cdf

    def counted(t: float, df: float) -> float:
        nonlocal calls
        calls += 1
        return real(t, df)

    monkeypatch.setattr(special, "t_cdf", counted)
    quantiles = 0
    for df in range(1, 400):
        special.t_ppf(0.975, df)
        special.t_ppf(0.9, df + 0.5)
        quantiles += 2
    assert calls > 0  # the count really went through t_cdf
    assert calls / quantiles < 30


@pytest.mark.parametrize("df", [0.5, 1, 2, 3, 30, 1000])
@pytest.mark.parametrize("p", [1e-10, 0.01, 0.3, 0.7, 0.975, 1 - 1e-10])
def test_t_ppf_inverts_cdf_across_df(df: float, p: float) -> None:
    t = t_ppf(p, df)
    assert math.isclose(t_cdf(t, df), p, rel_tol=1e-8, abs_tol=1e-13)


@pytest.mark.parametrize(
    ("x", "a", "b"),
    [(0.5, 1e5, 1e5), (0.5, 5000.5, 4900.5), (0.999, 3e4, 2.0), (0.5, 0.5, 2000.5)],
)
def test_betainc_never_raises_on_large_parameters(x: float, a: float, b: float) -> None:
    value = betainc(x, a, b)
    assert 0.0 <= value <= 1.0
    assert math.isclose(value + betainc(1.0 - x, b, a), 1.0, abs_tol=1e-9)


def test_betainc_large_symmetric_parameters_give_a_half() -> None:
    assert math.isclose(betainc(0.5, 1e5, 1e5), 0.5, abs_tol=1e-9)


def test_t_converges_for_very_large_df() -> None:
    # As df grows the t distribution tends to the standard normal.
    assert math.isclose(t_ppf(0.975, 1e6), 1.95996, abs_tol=1e-4)
    assert math.isclose(t_cdf(1.959964, 1e8), 0.975, abs_tol=1e-6)
