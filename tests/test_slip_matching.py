import unittest

from service.domain.slip_matching import (
    CARDINALITY_UNIT,
    Edge,
    candidate_edges,
    mandatory_pairs,
    optimal_match,
)


def edges_from(east, west, marks):
    return candidate_edges(sorted(east), sorted(west), marks)


def mandatory_keys(east, west, marks):
    edges = edges_from(east, west, marks)
    mandatory, _ = mandatory_pairs(sorted(east), sorted(west), edges)
    return {tuple(sorted((edges[i].east, edges[i].west))) for i in mandatory}


class CandidateEdgeTests(unittest.TestCase):
    def test_only_shared_landmarks_form_candidates(self):
        marks = {"e1": {"a", "b"}, "e2": {"x"}, "w1": {"a", "b"}, "w2": {"z"}}
        edges = edges_from(["e1", "e2"], ["w1", "w2"], marks)
        self.assertEqual([(edge.east, edge.west) for edge in edges], [("e1", "w1")])
        self.assertEqual(edges[0].shared, ["a", "b"])
        self.assertEqual(edges[0].weight, 2)

    def test_no_overlap_means_no_candidate(self):
        edges = edges_from(["e1"], ["w1"], {"e1": {"a"}, "w1": {"b"}})
        self.assertEqual(edges, [])

    def test_cost_prefers_one_more_pair_over_any_weight_gain(self):
        edge = Edge("e1", "w1", ["a"] * 1)
        self.assertEqual(edge.cost, CARDINALITY_UNIT - 1)
        # Even a 16-landmark edge cannot outweigh adding another pair.
        self.assertGreater(CARDINALITY_UNIT, 16)


class OptimalMatchingTests(unittest.TestCase):
    def test_forced_single_pair(self):
        marks = {"e1": {"a", "b"}, "w1": {"a", "b"}}
        edges = edges_from(["e1"], ["w1"], marks)
        pairs, shared, matched = optimal_match(["e1"], ["w1"], edges)
        self.assertEqual((pairs, shared), (1, 2))
        self.assertEqual(len(matched), 1)

    def test_cardinality_beats_weight(self):
        # A heavy single pair versus two lighter pairs: the two pairs must win.
        marks = {
            "e1": {"a", "b", "c", "d", "e"}, "e2": {"z"},
            "w1": {"a", "b", "c", "d", "e"}, "w2": {"z"},
        }
        edges = edges_from(["e1", "e2"], ["w1", "w2"], marks)
        pairs, shared, _ = optimal_match(["e1", "e2"], ["w1", "w2"], edges)
        self.assertEqual(pairs, 2)
        self.assertEqual(shared, 6)

    def test_weight_breaks_equal_cardinality(self):
        marks = {
            "e1": {"a", "b", "c"}, "e2": {"x"},
            "w1": {"a", "b", "c"}, "w2": {"a", "b", "x"},
        }
        edges = edges_from(["e1", "e2"], ["w1", "w2"], marks)
        pairs, shared, matched = optimal_match(["e1", "e2"], ["w1", "w2"], edges)
        self.assertEqual((pairs, shared), (2, 4))
        chosen = {tuple(sorted((edges[i].east, edges[i].west))) for i in matched}
        self.assertEqual(chosen, {("e1", "w1"), ("e2", "w2")})

    def test_result_is_a_valid_matching_under_reassignment(self):
        # Dense graph forces augmenting paths that reassign earlier choices.
        marks = {
            "e1": {"a"}, "e2": {"a"}, "e3": {"z"},
            "w1": {"a"}, "w2": {"a"}, "w3": {"z", "a"},
        }
        east, west = ["e1", "e2", "e3"], ["w1", "w2", "w3"]
        edges = edges_from(east, west, marks)
        _, _, matched = optimal_match(east, west, edges)
        chosen_east = [edges[i].east for i in matched]
        chosen_west = [edges[i].west for i in matched]
        self.assertEqual(len(chosen_east), len(set(chosen_east)))
        self.assertEqual(len(chosen_west), len(set(chosen_west)))


class MandatoryPairTests(unittest.TestCase):
    def test_symmetric_optima_have_no_recommendation(self):
        marks = {
            "e1": {"a", "b"}, "e2": {"a", "b"},
            "w1": {"a", "b"}, "w2": {"a", "b"},
        }
        self.assertEqual(mandatory_keys(["e1", "e2"], ["w1", "w2"], marks), set())

    def test_bottleneck_edge_is_the_only_recommendation(self):
        marks = {
            "e1": {"a"}, "e2": {"a"}, "e3": {"z"},
            "w1": {"a"}, "w2": {"a"}, "w3": {"z", "a"},
        }
        self.assertEqual(
            mandatory_keys(["e1", "e2", "e3"], ["w1", "w2", "w3"], marks),
            {("e3", "w3")},
        )

    def test_unique_weight_optimum_makes_both_edges_mandatory(self):
        marks = {
            "e1": {"a", "b"}, "e2": {"c"},
            "w1": {"a", "b"}, "w2": {"a", "c"},
        }
        self.assertEqual(
            mandatory_keys(["e1", "e2"], ["w1", "w2"], marks),
            {("e1", "w1"), ("e2", "w2")},
        )

    def test_partial_overlap_between_optima(self):
        # Two distinct full-cardinality optima exist, but they share e3-w3,
        # so that bottleneck edge is the only recommended pair.
        marks = {
            "e1": {"a"}, "e2": {"a"}, "e3": {"z"},
            "w1": {"a"}, "w2": {"a"}, "w3": {"z", "a"},
        }
        east, west = ["e1", "e2", "e3"], ["w1", "w2", "w3"]
        edges = edges_from(east, west, marks)
        pairs, shared, _ = optimal_match(east, west, edges)
        self.assertEqual((pairs, shared), (3, 3))
        self.assertEqual(mandatory_keys(east, west, marks), {("e3", "w3")})


if __name__ == "__main__":
    unittest.main()
