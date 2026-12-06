"""Pure bipartite matching for the two guard-post inquiry slips.

A candidate edge exists only when an east-post slip and a west-post slip name at
least one common landmark; its weight is the number of shared landmarks. The
business objective is lexicographic: first maximise the number of pairs (each
slip is used at most once), then maximise the summed shared-landmark count.

The recommendations are the edges that belong to *every* optimal matching, so a
recommendation is stable regardless of which optimum the engine happens to
return first.
"""

# One extra pair always outweighs any possible gain in shared-landmark count.
# Landmark lists are capped at 16 entries, so a single edge weighs at most 16.
CARDINALITY_UNIT = 1_000_000


class Edge:
    __slots__ = ("east", "west", "shared")

    def __init__(self, east, west, shared):
        self.east = east
        self.west = west
        self.shared = shared

    @property
    def weight(self):
        return len(self.shared)

    @property
    def cost(self):
        return CARDINALITY_UNIT - self.weight


class _Residual:
    """Min-cost flow via successive shortest augmenting paths.

    Arcs are rows in a shared table. Arc ``j`` and arc ``j ^ 1`` are reverse
    twins. Sending a unit flips capacity between the twins, which is exactly the
    residual update needed for reassignment (augmenting) paths.
    """

    def __init__(self, east_ids, west_ids, edges):
        self.east_count = len(east_ids)
        self.west_count = len(west_ids)
        self.source = 0
        self.west_offset = 1 + self.east_count
        self.sink = self.west_offset + self.west_count
        self.node_count = self.sink + 1
        self.arcs = []  # [tail, head, remaining_capacity, unit_cost, edge_index]
        self.adjacency = [[] for _ in range(self.node_count)]
        self.flow_edges = list(edges)
        for index in range(self.east_count):
            self._add(self.source, 1 + index, 0, None)
        for index in range(self.west_count):
            self._add(self.west_offset + index, self.sink, 0, None)
        for index, edge in enumerate(edges):
            self._add(1 + east_ids.index(edge.east),
                      self.west_offset + west_ids.index(edge.west),
                      edge.cost, index)

    def _add(self, tail, head, cost, edge_index):
        forward = len(self.arcs)
        self.arcs.append([tail, head, 1, cost, edge_index])
        self.arcs.append([head, tail, 0, -cost, None])
        self.adjacency[tail].append(forward)
        self.adjacency[head].append(forward + 1)

    def shortest_path(self):
        """Shortest augmenting path via SPFA (queue-based Bellman-Ford).

        The residual network can carry negative-cost reverse arcs, so plain
        Dijkstra is not valid; SPFA keeps the same shortest-path result while
        avoiding a full edge scan on every relaxation round.
        """
        from collections import deque

        distance = [None] * self.node_count
        previous = [None] * self.node_count
        distance[self.source] = 0
        queued = [False] * self.node_count
        queue = deque([self.source])
        queued[self.source] = True
        while queue:
            tail = queue.popleft()
            queued[tail] = False
            base = distance[tail]
            for arc_index in self.adjacency[tail]:
                _, head, capacity, cost, _ = self.arcs[arc_index]
                if capacity == 0:
                    continue
                candidate = base + cost
                if distance[head] is None or candidate < distance[head]:
                    distance[head] = candidate
                    previous[head] = arc_index
                    if not queued[head]:
                        queue.append(head)
                        queued[head] = True
        if distance[self.sink] is None:
            return None
        path = []
        node = self.sink
        while node != self.source:
            arc_index = previous[node]
            path.append(arc_index)
            node = self.arcs[arc_index][0]
        path.reverse()
        return path

    def solve(self):
        """Return (pair count, total shared landmarks, paired edge indices)."""
        total_cost = 0
        while True:
            path = self.shortest_path()
            if path is None:
                break
            for arc_index in path:
                self.arcs[arc_index][2] = 0
                self.arcs[arc_index ^ 1][2] = 1
                total_cost += self.arcs[arc_index][3]
        # The final matching is exactly the saturated slip-to-slip forward arcs;
        # path traces alone would also contain edges removed by reassignment.
        paired = [edge_index for arc_index, (_, _, capacity, _, edge_index)
                  in enumerate(self.arcs)
                  if edge_index is not None and capacity == 0]
        pairs = len(paired)
        shared_total = pairs * CARDINALITY_UNIT - total_cost
        return pairs, shared_total, paired


def candidate_edges(east_slips, west_slips, landmarks):
    """Build weighted candidate edges from current landmark sets."""
    edges = []
    for east in east_slips:
        east_marks = landmarks[east]
        for west in west_slips:
            shared = sorted(east_marks & landmarks[west])
            if shared:
                edges.append(Edge(east, west, shared))
    edges.sort(key=lambda edge: (edge.east, edge.west))
    return edges


def optimal_match(east_ids, west_ids, edges):
    """Return (pair count, summed shared count, frozenset of matched edges)."""
    network = _Residual(east_ids, west_ids, edges)
    pairs, shared_total, paired = network.solve()
    return pairs, shared_total, frozenset(paired)


def mandatory_pairs(east_ids, west_ids, edges):
    """Edges present in every lexicographically optimal matching.

    An edge is mandatory only when removing it makes every remaining solution
    strictly worse: fewer pairs, or the same pair count with a smaller total of
    shared landmarks. Testing the edges of one optimum is sufficient because an
    edge absent from that optimum can never belong to every optimum.
    """
    base_pairs, base_shared, matched = optimal_match(east_ids, west_ids, edges)
    mandatory = set()
    for edge_index in sorted(matched):
        reduced = [edge for index, edge in enumerate(edges) if index != edge_index]
        pairs, shared, _ = optimal_match(east_ids, west_ids, reduced)
        if pairs < base_pairs or (pairs == base_pairs and shared < base_shared):
            mandatory.add(edge_index)
    return mandatory, (base_pairs, base_shared)
