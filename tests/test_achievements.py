import unittest

from achievements import (
    DEFINITIONS,
    DEFINITIONS_BY_ID,
    AchievementDefinition,
    AchievementState,
    get_definition,
)


class DefinitionCatalogTests(unittest.TestCase):
    def test_ids_are_unique_and_index_matches_catalog(self):
        ids = [d.id for d in DEFINITIONS]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(set(DEFINITIONS_BY_ID), set(ids))
        for definition in DEFINITIONS:
            self.assertIs(DEFINITIONS_BY_ID[definition.id], definition)

    def test_thresholds_increase_within_each_metric(self):
        by_metric = {}
        for definition in DEFINITIONS:
            by_metric.setdefault(definition.metric, []).append(definition.threshold)
        for thresholds in by_metric.values():
            self.assertEqual(thresholds, sorted(thresholds))
            self.assertEqual(len(thresholds), len(set(thresholds)))

    def test_get_definition_hit_and_miss(self):
        self.assertEqual(get_definition("first_book_finished").threshold, 1)
        self.assertIsNone(get_definition("no_such_achievement"))

    def test_definition_validation(self):
        base = dict(
            id="x", title="X", description="d",
            metric="books_finished", threshold=1,
        )
        with self.assertRaises(ValueError):
            AchievementDefinition(**{**base, "threshold": 0})
        with self.assertRaises(ValueError):
            AchievementDefinition(**{**base, "metric": "pages_read"})
        with self.assertRaises(ValueError):
            AchievementDefinition(**{**base, "id": "has space"})
        with self.assertRaises(ValueError):
            AchievementDefinition(**{**base, "id": ""})


class AchievementStateTests(unittest.TestCase):
    def test_new_state_is_locked_with_zero_progress(self):
        state = AchievementState("first_book_finished")
        self.assertFalse(state.is_unlocked)
        self.assertEqual(state.progress, 0)
        self.assertIsNone(state.unlocked_at)

    def test_dict_round_trip_locked_and_unlocked(self):
        locked = AchievementState("first_hour_listened", progress=1200)
        self.assertEqual(AchievementState.from_dict(locked.to_dict()), locked)
        unlocked = AchievementState(
            "first_hour_listened", progress=3600,
            unlocked_at="2026-10-19T13:00:00+00:00",
        )
        restored = AchievementState.from_dict(unlocked.to_dict())
        self.assertEqual(restored, unlocked)
        self.assertTrue(restored.is_unlocked)

    def test_state_validation(self):
        with self.assertRaises(ValueError):
            AchievementState("")
        with self.assertRaises(ValueError):
            AchievementState("first_book_finished", progress=-1)
        with self.assertRaises(ValueError):
            AchievementState.from_dict(["not", "a", "mapping"])


if __name__ == "__main__":
    unittest.main()
