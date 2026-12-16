import random
import threading

import imagehash
import numpy as np
import pytest

from backend.hashing_utils import hamming_distance, imagehash_to_int
from backend.vptree import VPTree


class TestVPTree:
    def test_simple_integers(self):
        dist = lambda a, b: abs(a - b)
        points = [1, 5, 10, 12, 15, 20, 25]
        tree = VPTree(points, dist)

        results = tree.get_all_in_range(11, 2)
        assert sorted(p for p, _ in results) == [10, 12]

        results_exact = tree.get_all_in_range(5, 0)
        assert [p for p, _ in results_exact] == [5]

    def test_empty_single_and_duplicate_points(self):
        dist = lambda a, b: abs(a - b)

        empty_tree = VPTree([], dist)
        assert empty_tree.get_all_in_range(10, 5) == []

        single_tree = VPTree([42], dist)
        assert single_tree.get_all_in_range(42, 0) == [(42, 0)]
        assert single_tree.get_all_in_range(50, 2) == []

        dup_tree = VPTree([7, 7, 7], dist)
        assert [p for p, _ in dup_tree.get_all_in_range(7, 0)] == [7]

    def test_64bit_int_hamming_matches_bruteforce(self):
        rng = random.Random(12345)
        base = rng.getrandbits(64)
        # Create a mix of near neighbors (1-6 bit flips) and random 64-bit hashes
        points = [base]
        for bit_flips in range(1, 7):
            mask = 0
            for b in rng.sample(range(64), bit_flips):
                mask |= 1 << b
            points.append(base ^ mask)
        points.extend(rng.getrandbits(64) for _ in range(150))
        unique_points = list(dict.fromkeys(points))

        tree = VPTree(unique_points, hamming_distance)

        for query in [base, unique_points[3], unique_points[-1]]:
            for threshold in (0, 3, 5, 10):
                got = {p for p, d in tree.get_all_in_range(query, threshold)}
                expected = {p for p in unique_points if hamming_distance(query, p) <= threshold}
                assert got == expected

    def test_imagehash_objects_with_hamming_distance(self):
        # Construct deterministic ImageHash objects from 8x8 bool arrays
        base_arr = np.zeros((8, 8), dtype=bool)
        base_arr[:4, :4] = True
        h0 = imagehash.ImageHash(base_arr)

        near_arr = base_arr.copy()
        near_arr[0, 0] = not near_arr[0, 0]
        near_arr[1, 1] = not near_arr[1, 1]
        h_near = imagehash.ImageHash(near_arr)

        far_arr = ~base_arr
        h_far = imagehash.ImageHash(far_arr)

        tree = VPTree([h0, h_near, h_far], hamming_distance)
        matches = tree.get_all_in_range(h0, 5)
        matched_hashes = {h for h, _ in matches}

        assert h0 in matched_hashes
        assert h_near in matched_hashes
        assert h_far not in matched_hashes
        assert hamming_distance(h0, h_near) == 2
        assert imagehash_to_int(h0) != imagehash_to_int(h_far)

    def test_cancel_event_stops_build_and_search(self):
        cancel_event = threading.Event()
        cancel_event.set()

        tree_cancelled_build = VPTree(list(range(50)), lambda a, b: abs(a - b), cancel_event=cancel_event)
        assert tree_cancelled_build.root is None
        assert tree_cancelled_build.get_all_in_range(10, 5) == []

        active_tree = VPTree(list(range(50)), lambda a, b: abs(a - b))
        assert active_tree.get_all_in_range(10, 5, cancel_event=cancel_event) == []
