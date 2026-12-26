from app.ops.metrics import RequestMetrics


def test_metrics_are_constant_memory_and_do_not_label_by_raw_user_input():
    metrics=RequestMetrics()
    for i in range(10000):
        started=metrics.begin()
        metrics.finish("GET","/api/users/{user_id}",200,started)
    output=metrics.prometheus_text()
    assert 'route="2xx:/api/users/{user_id}"' in output
    assert '10000' in output
    assert not hasattr(metrics,"_duration")
    assert len(metrics._counts)==1
