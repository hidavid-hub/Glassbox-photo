"""Vectorized NumPy uint64 Hamming matcher using 256-byte popcount lookup table."""

from collections import defaultdict

import numpy as np

# Precomputed popcount lookup table for all 256 byte values
_POPCOUNT_LUT = np.array([bin(i).count("1") for i in range(256)], dtype=np.uint8)


class _UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def find_similar_pairs_numpy(
    hashes_uint64: list[int],
    threshold: int,
    cancel_event=None,
    chunk_size: int = 512,
) -> list[list[int]]:
    """
    Finds all connected components of 64-bit hashes within `threshold` Hamming distance.

    Uses chunked vectorized NumPy uint64 XOR + 8-byte LUT popcount so memory usage
    stays bounded even for tens of thousands of hashes.

    Returns:
        List of index groups (each sorted list[int] of length >= 2).
    """
    n = len(hashes_uint64)
    if n < 2:
        return []

    max_dist = max(0, min(64, int(threshold)))
    arr = np.array([int(h) & 0xFFFFFFFFFFFFFFFF for h in hashes_uint64], dtype=np.uint64)
    uf = _UnionFind(n)
    step = max(1, int(chunk_size))

    for start in range(0, n, step):
        if cancel_event is not None and cancel_event.is_set():
            return []

        end = min(start + step, n)
        # Only compare against j > i (upper triangle) to halve work
        block = arr[start:end, None] ^ arr[None, start:]
        byte_view = block.view(np.uint8).reshape(end - start, n - start, 8)
        dists = _POPCOUNT_LUT[byte_view].sum(axis=2, dtype=np.uint8)

        rows, cols = np.nonzero(dists <= max_dist)
        for r, c in zip(rows.tolist(), cols.tolist()):
            i = start + r
            j = start + c
            if j > i:
                uf.union(i, j)

    if cancel_event is not None and cancel_event.is_set():
        return []

    components: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        components[uf.find(idx)].append(idx)

    return [sorted(group) for group in components.values() if len(group) > 1]
