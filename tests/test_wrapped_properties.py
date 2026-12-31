"""Quantized 7 by 24 heatmaps must agree across the CLI and the Worker."""

import base64
import json
import subprocess
from fractions import Fraction
from itertools import groupby
from threading import Timer

import msgpack
import pytest
from conftest import WRAPPED_WEBSITE_DIR, require_wrapped_node_deps
from hypothesis import example, given, settings
from hypothesis import strategies as st

from claude_history_explorer.models import WrappedStoryV3
from claude_history_explorer.wrapped import (
    decode_wrapped_story_v3,
    encode_wrapped_story_v3,
)

# Dense, sparse, and right at the break-even point of 84 runs.
HEATMAPS = st.one_of(
    st.binary(min_size=168, max_size=168).map(list),
    st.dictionaries(st.integers(0, 167), st.integers(1, 1_000_000), max_size=32).map(
        lambda counts: [counts.get(i, 0) for i in range(168)]
    ),
    st.binary(min_size=84, max_size=84).map(
        lambda values: [v for v in values for _ in range(2)]
    ),
)


def encode_grid(grid):
    story = WrappedStoryV3(
        y=2024,
        hm=grid,
        ma=[0] * 12,
        mh=[0] * 12,
        ms=[0] * 12,
        sk=[0] * 4,
        tk={
            "input": 0,
            "output": 0,
            "total": 0,
            "cache_read": 0,
            "cache_create": 0,
            "models": {},
        },
    )
    return encode_wrapped_story_v3(story)


@given(HEATMAPS)
@example([0, 0, 1, 1] * 42)
@example([0, 1] * 84)
@example([0] * 168)
def test_heatmap_wire_format(grid):
    """Compute the reference grid with rational arithmetic and independent runs."""
    peak = max(grid) or 1
    expected = [round(Fraction(count * 15, peak)) for count in grid]
    runs = [(value, len(list(group))) for value, group in groupby(expected)]
    encoded = encode_grid(grid)
    padded = encoded + "=" * (-len(encoded) % 4)
    wire = msgpack.unpackb(base64.urlsafe_b64decode(padded), raw=False)
    compressed = 2 * len(runs) < len(grid)
    assert wire.get("hm_rle", False) is compressed
    assert wire["hm"] == (
        [item for pair in runs for item in pair] if compressed else expected
    )
    assert decode_wrapped_story_v3(encoded).hm == expected


@pytest.fixture(scope="module")
def worker_decoder():
    """Reuse one local TypeScript process so Hypothesis can shrink individual inputs."""
    require_wrapped_node_deps()
    script = """
        import { createInterface } from 'node:readline';
        import { decodeWrappedStoryV3, validateStoryV3 } from './src/decoder.ts';
        for await (const line of createInterface({ input: process.stdin })) {
            try {
                const story = decodeWrappedStoryV3(line);
                const check = validateStoryV3(story);
                console.log(JSON.stringify(check.valid ? story.hm : check.error));
            } catch (error) {
                console.log(JSON.stringify(String(error)));
            }
        }
    """
    with subprocess.Popen(
        ["node", "--import", "tsx", "--input-type=module", "-e", script],
        cwd=WRAPPED_WEBSITE_DIR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ) as process:

        def decode(encoded):
            print(encoded, file=process.stdin, flush=True)
            line = process.stdout.readline()
            assert line, "TypeScript decoder stopped or timed out"
            return json.loads(line)

        # Bound the whole bridge run even if the decoder stops replying.
        watchdog = Timer(60, process.kill)
        watchdog.start()
        try:
            yield decode
        finally:
            watchdog.cancel()


@settings(deadline=None)  # The first read includes Node startup.
@given(grid=HEATMAPS)
@example(grid=[0, 1] * 84)
@example(grid=[0] * 168)
def test_worker_and_cli_decode_the_same_grid(worker_decoder, grid):
    encoded = encode_grid(grid)
    assert worker_decoder(encoded) == decode_wrapped_story_v3(encoded).hm
