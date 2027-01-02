from scripts.load_test import Aggregate, Result


def test_throughput_uses_elapsed_wall_time_not_summed_latency() -> None:
    agg = Aggregate()
    agg.add(Result(status_code=200, duration=1.0))
    agg.add(Result(status_code=200, duration=1.0))
    agg.elapsed_seconds = 1.0
    assert agg.rps == 2.0
    assert agg.avg_latency == 1.0
