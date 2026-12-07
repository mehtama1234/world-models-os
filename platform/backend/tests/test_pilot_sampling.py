import pytest

from app.engines.pilot_sampling import sample_indices


def test_sample_indices_replay_and_bind_protocol_batch_and_frame_order():
    seed = "01" * 32
    protocol = "ab" * 32
    frame = ["run-a", "run-b", "run-c", "run-d"]
    first = sample_indices(seed, protocol, 0, frame, 2)
    assert first == sample_indices(seed, protocol, 0, frame, 2)
    assert first != sample_indices(seed, protocol, 1, frame, 2)
    assert first != sample_indices(seed, "cd" * 32, 0, frame, 2)
    assert len(first) == len(set(first)) == 2


@pytest.mark.parametrize("arguments", [
    ("bad", "ab" * 32, 0, ["a"], 1),
    ("01" * 32, "bad", 0, ["a"], 1),
    ("01" * 32, "ab" * 32, -1, ["a"], 1),
    ("01" * 32, "ab" * 32, 0, ["a", "a"], 1),
    ("01" * 32, "ab" * 32, 0, ["a"], 2),
])
def test_sample_indices_reject_invalid_inputs(arguments):
    with pytest.raises(ValueError):
        sample_indices(*arguments)
