import pytest
from backend.h2_stress_local import benchmark, make_inputs

@pytest.mark.parametrize('size',[0,11,1001,True])
def test_bad_scale(size):
    with pytest.raises(ValueError):
        make_inputs(size)


def test_unique_clones():
    items,f,a=make_inputs(20)
    ids={s.facility_id for s in items}
    assert len(ids)==20 and set(f)==set(a)==ids


def test_stress_replay():
    result=benchmark(20)
    assert result['facilities']==20 and result['intents']==21
    assert result['checks']>0 and result['max_tick_ms']>=result['median_tick_ms']>=0
