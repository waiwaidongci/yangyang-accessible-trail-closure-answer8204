import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from service.application import Application
from service.domain.workflow import ACTIONS, REPLAY_ACTIONS, configure
from service.errors import ServiceError
from service.scenario import load_steps, play

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "slip-pairing-demo.json"


class SlipCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = Application(Path(directory.name) / "slips.db",
                               configure, ACTIONS, REPLAY_ACTIONS)

    def call(self, action, data, token=None):
        return self.app.dispatch(action, data, token)[0]

    def status(self, status, action, data):
        with self.assertRaises(ServiceError) as caught:
            self.call(action, data)
        self.assertEqual(caught.exception.status, status)
        return caught.exception

    def register(self, slip, post, at, landmarks):
        return self.call("register-inquiry-slip",
                         {"slip": slip, "post": post, "at": at, "landmarks": landmarks})

    def seed_four(self):
        # e1/w1 share three landmarks; e2/w2 share one; cross edges also exist.
        self.register("e1", "east", 10, ["bridge", "gate", "pond"])
        self.register("e2", "east", 11, ["pond"])
        self.register("w1", "west", 12, ["bridge", "gate", "pond", "tower"])
        self.register("w2", "west", 13, ["bridge", "pond"])

    def race_correction_and_merge(self, corrected_landmarks):
        from concurrent.futures import ThreadPoolExecutor

        def correct(_):
            try:
                self.call("correct-inquiry-landmarks",
                          {"slip": "w1", "revision": 2, "at": 50,
                           "landmarks": corrected_landmarks})
                return "corrected"
            except ServiceError:
                return "correction_rejected"

        def merge(_):
            try:
                self.call("merge-slip-pair",
                          {"merge": "m1", "east_slip": "e1", "west_slip": "w1", "at": 50})
                return "merged"
            except ServiceError:
                return "merge_rejected"

        with ThreadPoolExecutor(max_workers=2) as pool:
            return set(pool.map(lambda job: job(0), [correct, merge]))


class RegistrationTests(SlipCase):
    def test_duplicate_landmarks_are_rejected(self):
        self.status(422, "register-inquiry-slip",
                    {"slip": "e1", "post": "east", "at": 5,
                     "landmarks": ["pond", "gate", "pond"]})

    def test_register_stores_sorted_unique_landmarks(self):
        result = self.register("e1", "east", 5, ["pond", "gate"])
        self.assertEqual(result["landmarks"], ["gate", "pond"])
        self.assertEqual(result["revision"], 1)

    def test_duplicate_slip_identifier_conflicts(self):
        self.register("e1", "east", 5, ["gate"])
        self.status(409, "register-inquiry-slip",
                    {"slip": "e1", "post": "east", "at": 6, "landmarks": ["gate"]})

    def test_post_and_landmark_validation(self):
        self.status(422, "register-inquiry-slip",
                    {"slip": "e9", "post": "north", "at": 5, "landmarks": ["gate"]})
        self.status(422, "register-inquiry-slip",
                    {"slip": "e9", "post": "east", "at": 5, "landmarks": []})
        self.status(404, "inquiry-slip-history", {"slip": "missing"})


class RecommendationTests(SlipCase):
    def test_unique_weighted_optimum_recommends_every_edge(self):
        self.seed_four()
        result = self.call("recommend-slip-pairs", {})
        self.assertEqual(result["optimal_pair_count"], 2)
        self.assertEqual(result["optimal_shared_total"], 4)
        self.assertEqual(
            [(p["east_slip"], p["west_slip"]) for p in result["recommended"]],
            [("e1", "w1"), ("e2", "w2")],
        )

    def test_ambiguous_optimum_recommends_nothing(self):
        for slip, marks in (("e1", ["a", "b"]), ("e2", ["a", "b"]),
                            ("w1", ["a", "b"]), ("w2", ["a", "b"])):
            self.register(slip, "east" if slip.startswith("e") else "west", 1, marks)
        result = self.call("recommend-slip-pairs", {})
        self.assertEqual(result["optimal_pair_count"], 2)
        self.assertEqual(result["recommended"], [])

    def test_no_candidate_when_landmarks_disjoint(self):
        self.register("e1", "east", 1, ["a"])
        self.register("w1", "west", 1, ["b"])
        result = self.call("recommend-slip-pairs", {})
        self.assertEqual(result["optimal_pair_count"], 0)
        self.assertEqual(result["recommended"], [])

    def test_recommendation_is_idempotent_and_uses_live_state(self):
        self.seed_four()
        first = self.call("recommend-slip-pairs", {})
        second = self.call("recommend-slip-pairs", {})
        self.assertEqual(first, second)


class MergeTests(SlipCase):
    def test_only_recommended_pair_can_merge(self):
        self.seed_four()
        self.status(409, "merge-slip-pair",
                    {"merge": "m0", "east_slip": "e1", "west_slip": "w2", "at": 20})
        merged = self.call("merge-slip-pair",
                           {"merge": "m1", "east_slip": "e2", "west_slip": "w2", "at": 20})
        self.assertEqual(merged["shared_landmarks"], ["pond"])
        self.assertEqual(merged["shared_count"], 1)
        self.assertEqual(merged["revisions"], {"east_slip": 1, "west_slip": 1})

    def test_each_slip_merges_at_most_once(self):
        self.seed_four()
        self.call("merge-slip-pair",
                  {"merge": "m1", "east_slip": "e2", "west_slip": "w2", "at": 20})
        self.status(409, "merge-slip-pair",
                    {"merge": "m2", "east_slip": "e2", "west_slip": "w1", "at": 21})
        self.status(409, "merge-slip-pair",
                    {"merge": "m3", "east_slip": "e1", "west_slip": "w2", "at": 21})

    def test_post_order_is_enforced(self):
        self.register("e1", "east", 1, ["a"])
        self.register("e2", "east", 1, ["a"])
        self.status(422, "merge-slip-pair",
                    {"merge": "m", "east_slip": "e1", "west_slip": "e2", "at": 5})

    def test_merged_slips_leave_the_open_pool(self):
        self.seed_four()
        self.call("merge-slip-pair",
                  {"merge": "m1", "east_slip": "e2", "west_slip": "w2", "at": 20})
        result = self.call("recommend-slip-pairs", {})
        self.assertEqual(
            [(p["east_slip"], p["west_slip"]) for p in result["recommended"]],
            [("e1", "w1")],
        )
        self.assertEqual(result["optimal_pair_count"], 1)


class CorrectionTests(SlipCase):
    def test_correction_uses_compare_and_swap_revision(self):
        self.register("w1", "west", 10, ["a", "b"])
        result = self.call("correct-inquiry-landmarks",
                           {"slip": "w1", "revision": 2, "at": 12, "landmarks": ["a", "c"]})
        self.assertEqual(result["landmarks"], ["a", "c"])
        self.status(409, "correct-inquiry-landmarks",
                    {"slip": "w1", "revision": 2, "at": 13, "landmarks": ["a"]})
        self.status(409, "correct-inquiry-landmarks",
                    {"slip": "w1", "revision": 3, "at": 5, "landmarks": ["a"]})

    def test_late_correction_keeps_merge_but_repairs_remaining_pairs(self):
        self.seed_four()
        self.call("merge-slip-pair",
                  {"merge": "m1", "east_slip": "e2", "west_slip": "w2", "at": 20})
        # The correction removes every landmark that justified e2-w2.
        self.call("correct-inquiry-landmarks",
                  {"slip": "w2", "revision": 2, "at": 30, "landmarks": ["summit"]})
        view = self.call("read-slip-pairing", {"at": 35})
        # The merge is retained even though its evidence is now overturned.
        self.assertEqual([m["merge_id"] for m in view["merged"]], ["m1"])
        self.assertEqual(view["merged"][0]["shared_landmarks"], ["pond"])
        # Remaining open slips are re-paired on their current landmarks.
        self.assertEqual(
            [(p["east_slip"], p["west_slip"]) for p in view["recommended"]],
            [("e1", "w1")],
        )

    def test_concurrent_correction_blocks_merge_once_pair_drops_off(self):
        self.register("e1", "east", 1, ["a", "b"])
        self.register("w1", "west", 1, ["a", "b"])
        # Correction lands first in the ledger at t=50.
        self.call("correct-inquiry-landmarks",
                  {"slip": "w1", "revision": 2, "at": 50, "landmarks": ["z"]})
        # Verification at the same timestamp must now be refused because the pair
        # is no longer part of any optimal matching.
        error = self.status(409, "merge-slip-pair",
                            {"merge": "m1", "east_slip": "e1", "west_slip": "w1", "at": 50})
        self.assertEqual(error.code, "pair_not_recommended")
        self.assertEqual(self.call("read-slip-pairing", {"at": 50})["merged"], [])

    def test_backdated_merge_is_refused_after_correction(self):
        self.register("e1", "east", 1, ["a", "b"])
        self.register("w1", "west", 1, ["a", "b"])
        self.call("correct-inquiry-landmarks",
                  {"slip": "w1", "revision": 2, "at": 50, "landmarks": ["z"]})
        error = self.status(409, "merge-slip-pair",
                            {"merge": "m1", "east_slip": "e1", "west_slip": "w1", "at": 49})
        self.assertEqual(error.code, "event_backdated")

    def test_correction_racing_an_existing_merge_is_rejected_but_merge_kept(self):
        self.register("e1", "east", 1, ["a", "b"])
        self.register("w1", "west", 1, ["a", "b"])
        self.call("merge-slip-pair",
                  {"merge": "m1", "east_slip": "e1", "west_slip": "w1", "at": 50})
        # A same-time correction cannot silently coexist with the booked merge.
        error = self.status(409, "correct-inquiry-landmarks",
                            {"slip": "w1", "revision": 2, "at": 50, "landmarks": ["z"]})
        self.assertEqual(error.code, "merge_raced_correction")
        # The merge record is retained with the landmark snapshot taken at merge time.
        merged = self.call("read-slip-pairing", {"at": 51})["merged"]
        self.assertEqual(merged[0]["shared_landmarks"], ["a", "b"])

    def test_harmless_correction_still_allows_merge(self):
        self.register("e1", "east", 1, ["a", "b"])
        self.register("w1", "west", 1, ["a", "b"])
        self.call("correct-inquiry-landmarks",
                  {"slip": "w1", "revision": 2, "at": 50, "landmarks": ["a", "b", "c"]})
        merged = self.call("merge-slip-pair",
                           {"merge": "m1", "east_slip": "e1", "west_slip": "w1", "at": 50})
        self.assertEqual(merged["shared_landmarks"], ["a", "b"])


class RaceResolutionTests(SlipCase):
    def test_same_time_race_never_leaves_an_invalid_merge(self):
        def fresh_case():
            case = SlipCase()
            case.setUp()
            self.addCleanup(case.doCleanups)
            case.register("e1", "east", 1, ["a", "b"])
            case.register("w1", "west", 1, ["a", "b"])
            return case

        seen = set()
        for _ in range(20):
            case = fresh_case()
            statuses = case.race_correction_and_merge(["z"])
            seen.add(frozenset(statuses))
            # The two operations must never both commit.
            self.assertFalse({"corrected", "merged"} <= statuses)
            merged = case.call("read-slip-pairing", {"at": 51})["merged"]
            if "merged" in statuses:
                # Merge won: its original landmark snapshot is retained.
                self.assertEqual(merged[0]["shared_landmarks"], ["a", "b"])
            else:
                # Correction won: no merge survives.
                self.assertEqual(merged, [])
        # Both physical orderings should occur across the repeated trials.
        self.assertEqual(seen, {frozenset(("corrected", "merge_rejected")),
                                frozenset(("correction_rejected", "merged"))})


class ReadBackTests(SlipCase):
    def test_read_back_distinguishes_recommendations_from_merges(self):
        self.seed_four()
        self.call("merge-slip-pair",
                  {"merge": "m1", "east_slip": "e2", "west_slip": "w2", "at": 20})
        view = self.call("read-slip-pairing", {"at": 25})
        self.assertEqual(
            [(p["east_slip"], p["west_slip"]) for p in view["recommended"]],
            [("e1", "w1")],
        )
        self.assertEqual([m["merge_id"] for m in view["merged"]], ["m1"])

    def test_historical_read_back_reconstructs_past_recommendations(self):
        self.seed_four()
        self.call("merge-slip-pair",
                  {"merge": "m1", "east_slip": "e2", "west_slip": "w2", "at": 20})
        self.call("correct-inquiry-landmarks",
                  {"slip": "w2", "revision": 2, "at": 30, "landmarks": ["summit"]})
        # At t=15 nothing was merged yet and both pairs were recommended.
        early = self.call("read-slip-pairing", {"at": 15})
        self.assertEqual(early["merged"], [])
        self.assertEqual(len(early["recommended"]), 2)
        # At t=25 the merge exists and the correction is not yet visible.
        middle = self.call("read-slip-pairing", {"at": 25})
        self.assertEqual([m["merge_id"] for m in middle["merged"]], ["m1"])
        self.assertEqual(
            [(p["east_slip"], p["west_slip"]) for p in middle["recommended"]],
            [("e1", "w1")],
        )

    def test_revision_history_is_retained(self):
        self.register("w1", "west", 10, ["a", "b"])
        self.call("correct-inquiry-landmarks",
                  {"slip": "w1", "revision": 2, "at": 12, "landmarks": ["a"]})
        history = self.call("inquiry-slip-history", {"slip": "w1"})
        self.assertEqual([row["revision"] for row in history["revisions"]], [2, 1])
        self.assertEqual(history["revisions"][0]["landmarks"], ["a"])


class IdempotencyTests(SlipCase):
    def test_writes_replay_through_request_identifier(self):
        payload = {"slip": "e1", "post": "east", "at": 1, "landmarks": ["a"]}
        first, replayed_first = self.app.dispatch("register-inquiry-slip", payload, "req-1")
        second, replayed_second = self.app.dispatch("register-inquiry-slip", payload, "req-1")
        self.assertFalse(replayed_first)
        self.assertTrue(replayed_second)
        self.assertEqual(first, second)
        with self.assertRaises(ServiceError):
            self.app.dispatch("register-inquiry-slip",
                              {**payload, "landmarks": ["b"]}, "req-1")

    def test_reads_ignore_request_identifier_and_reflect_live_state(self):
        self.register("e1", "east", 1, ["a"])
        self.register("w1", "west", 1, ["a"])
        before, replayed = self.app.dispatch("recommend-slip-pairs", {}, "read-1")
        self.assertFalse(replayed)
        self.assertEqual(len(before["recommended"]), 1)
        self.call("correct-inquiry-landmarks",
                  {"slip": "w1", "revision": 2, "at": 2, "landmarks": ["z"]})
        after, replayed = self.app.dispatch("recommend-slip-pairs", {}, "read-1")
        self.assertFalse(replayed)
        self.assertEqual(after["recommended"], [])


class ScenarioFixtureTests(SlipCase):
    def test_documented_scenario_replays_end_to_end(self):
        steps = load_steps(FIXTURE)
        results = play(self.app, steps)
        self.assertEqual(results["passed"], len(steps))
        self.assertTrue(all(step.action in ACTIONS for step in steps))


if __name__ == "__main__":
    unittest.main()
