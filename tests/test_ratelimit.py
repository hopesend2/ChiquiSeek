from tgshare.hub.ratelimit import TokenBucket, UserLimits


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_bucket_refills_over_time():
    c = Clock()
    b = TokenBucket(rate=0.5, burst=1, clock=c)  # 1 cada 2 s
    assert b.take() and not b.take()
    c.t = 1.9
    assert not b.take()
    c.t = 2.0
    assert b.take() and not b.take()


def test_bucket_burst_is_capped():
    c = Clock()
    b = TokenBucket(rate=10, burst=3, clock=c)
    c.t = 100
    assert [b.take() for _ in range(5)] == [True, True, True, False, False]


def test_user_limits_per_kind_and_general():
    c = Clock()
    lim = UserLimits(c)
    assert lim.allow("search") and not lim.allow("search")  # 1 búsqueda cada 2 s
    assert lim.allow("browse") and not lim.allow("browse")
    assert [lim.allow("connect") for _ in range(6)].count(True) == 5
    c.t = 2.0
    assert lim.allow("search")
    c.t = 100
    assert [lim.allow("any") for _ in range(60)].count(True) == 50  # «any» solo se cobra una vez por mensaje


def test_strikes_accumulate_and_decay():
    c = Clock()
    lim = UserLimits(c, max_strikes=3, strike_window=10)
    assert not lim.strike() and not lim.strike()
    c.t = 20  # pasó la ventana sin infracciones: se perdona
    assert not lim.strike() and not lim.strike()
    assert lim.strike()
