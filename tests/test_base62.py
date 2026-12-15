import asyncio

import pytest

from app.services.id_generator import DistributedIDGenerator, decode_base62, encode_base62


def test_base62_roundtrip():
    for num in [0, 1, 61, 62, 3844, 100_000_000, 999_999_999_999]:
        encoded = encode_base62(num)
        assert decode_base62(encoded) == num


def test_base62_invalid_inputs():
    with pytest.raises(ValueError):
        encode_base62(-1)
    with pytest.raises(ValueError):
        decode_base62("")
    with pytest.raises(ValueError):
        decode_base62("abc$12")


async def test_distributed_id_block_allocation_across_nodes(test_env):
    redis = test_env["redis"]
    session_factory = test_env["session_factory"]

    node_a = DistributedIDGenerator(redis_client=redis, block_size=5, start_offset=100_000_000)
    node_b = DistributedIDGenerator(redis_client=redis, block_size=5, start_offset=100_000_000)

    async with session_factory() as db:
        ids_a, ids_b = await asyncio.gather(
            asyncio.gather(*(node_a.next_id(db) for _ in range(12))),
            asyncio.gather(*(node_b.next_id(db) for _ in range(12))),
        )

    combined = ids_a + ids_b
    assert len(combined) == 24
    assert len(set(combined)) == 24  # Strictly unique across concurrent distributed nodes.
