import random
import statistics

class VPTree:
    """
    Vantage Point Tree implementation for efficient nearest neighbor search.
    """
    def __init__(self, points, distance_func, cancel_event=None):
        self.distance_func = distance_func
        self.cancel_event = cancel_event
        self.root = self._build_tree(points)

    class Node:
        def __init__(self, vantage_point, threshold, left=None, right=None):
            self.vantage_point = vantage_point
            self.threshold = threshold
            self.left = left
            self.right = right

    def _build_tree(self, points):
        if not points or (self.cancel_event is not None and self.cancel_event.is_set()):
            return None

        # Select a random vantage point
        vp = points[random.randint(0, len(points) - 1)]

        # If only one point, it's a leaf
        if len(points) == 1:
            return self.Node(vp, 0)

        # Calculate distances from VP to all other points once
        point_distances = [(p, self.distance_func(vp, p)) for p in points if p != vp]

        if not point_distances:  # Safe guard when all points equal vp
            return self.Node(vp, 0)

        # Find median distance
        median = statistics.median(d for _, d in point_distances)

        # Split points into left (closer/equal) and right (farther) subtrees
        left_points = []
        right_points = []
        for p, d in point_distances:
            if d <= median:
                left_points.append(p)
            else:
                right_points.append(p)

        return self.Node(
            vantage_point=vp,
            threshold=median,
            left=self._build_tree(left_points),
            right=self._build_tree(right_points)
        )

    def get_all_in_range(self, query, max_distance, cancel_event=None):
        """
        Finds all points in the tree within max_distance of the query point.
        Returns a list of (point, distance) tuples.
        """
        results = []
        active_cancel = cancel_event if cancel_event is not None else self.cancel_event
        self._search(self.root, query, max_distance, results, active_cancel)
        return results

    def _search(self, node, query, max_distance, results, cancel_event=None):
        if not node or (cancel_event is not None and cancel_event.is_set()):
            return

        dist = self.distance_func(query, node.vantage_point)

        if dist <= max_distance:
            results.append((node.vantage_point, dist))

        # Check left child (inside threshold)
        # If dist - max_distance <= threshold, then points in the left child *might* be within range
        if node.left and dist - max_distance <= node.threshold:
            self._search(node.left, query, max_distance, results, cancel_event)

        # Check right child (outside threshold)
        # If dist + max_distance > threshold, then points in the right child *might* be within range
        if node.right and dist + max_distance > node.threshold:
            self._search(node.right, query, max_distance, results, cancel_event)
