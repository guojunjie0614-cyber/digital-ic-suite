"""Produce per-cycle stimulus and exact scoreboard values in the current run directory."""

from collections import deque
from fractions import Fraction
from pathlib import Path
from random import Random


def dot(x, weights):
    total = sum(a * b for a, b in zip(x, weights))
    return min(127, max(-128, round(Fraction(total, 16))))


def pack(values):
    return sum((v & 255) << (8 * lane) for lane, v in enumerate(values))


def workload(sparse):
    rng = Random(41)

    def vector(limit):
        return [rng.randrange(-limit, limit) for _ in range(4)]

    weights = [[1, 0, 0, 0], [127] * 4, [-128] * 4] + [vector(16) for _ in range(5)]
    commands = [(1, i, w) for i, w in enumerate(weights)]
    # ±0.5, ±1.5, ±2.5, negative floor, and both saturation boundaries.
    commands += [(0, 0, [x, 0, 0, 0]) for x in (8, -8, 24, -24, 40, -40, -9, 7)]
    commands += [(0, 1, [127] * 4), (0, 1, [-128] * 4), (0, 2, [-128] * 4)]
    commands += [(0, rng.randrange(3, 8), vector(32)) for _ in range(25)]
    commands += [(1, 3, [3, -1, 2, -4]), (0, 3, [7, -12, 13, -2])]
    commands += [(0, rng.randrange(3, 8), vector(128)) for _ in range(27)]
    # Keep the same commands and operand values across the two traffic patterns.
    traffic = deque()
    for command in commands:
        if sparse:
            traffic.extend([None] * rng.randrange(4))
        traffic.append(command)

    memory = {}
    pipeline = deque([None] * 3)
    rows = []
    retired = 0
    while traffic or any(x is not None for x in pipeline):
        cycle = len(rows)
        sink = int(not sparse or cycle % 9 not in (1, 2, 3))
        output = pipeline[0]
        ready = int(output is None or sink)
        cmd = traffic[0] if traffic else None
        valid = int(cmd is not None)
        write, addr, data = cmd if valid else (0, 0, vector(128))
        rows.append(f"{valid} {write} {addr} {pack(data):08x} {sink} {ready} "
                    f"{int(output is not None)} {(output or 0) & 255:02x}")
        if traffic and (not valid or ready):
            traffic.popleft()
        if ready:
            retired += int(pipeline.popleft() is not None)
            value = None
            if valid and write:
                memory[addr] = data
            elif valid:
                value = dot(data, memory[addr])
            pipeline.append(value)
    assert retired == 64 and len(memory) == 8
    return [*rows, "0 0 0 00000000 1 1 0 00"]  # drain and detect spurious outputs


if __name__ == "__main__":
    for name in ("dense", "sparse"):
        rows = workload(name == "sparse")
        Path(name + ".txt").write_text(f"{len(rows)}\n" + "\n".join(rows) + "\n")
        print(f"{name} cycles={len(rows)} operations=64")
