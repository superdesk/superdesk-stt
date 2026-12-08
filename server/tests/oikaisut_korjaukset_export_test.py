from datetime import datetime, timezone
import unittest
from unittest.mock import patch

from stt.helpers import mongo_helpers
from stt.oikaisut_korjaukset_export import enrich_items

_WINTER_WINDOW = (
    datetime(2026, 1, 14, 18, tzinfo=timezone.utc),
    datetime(2026, 1, 15, 12, tzinfo=timezone.utc),
)


class OikaisutKorjauksetExportTestCase(unittest.TestCase):
    def test_publication_window_uses_helsinki_date_after_midnight(self):
        now = datetime(2026, 1, 14, 22, 30, tzinfo=timezone.utc)

        self.assertEqual(
            (_WINTER_WINDOW[0], now),
            enrich_items._get_publication_window_utc(now),
        )

    def test_publication_window_utc_in_winter(self):
        self.assertEqual(
            _WINTER_WINDOW, enrich_items._get_publication_window_utc(_WINTER_WINDOW[1])
        )

    def test_publication_window_utc_in_summer(self):
        now = datetime(2026, 7, 15, 12, tzinfo=timezone.utc)
        self.assertEqual(
            (datetime(2026, 7, 14, 17, tzinfo=timezone.utc), now),
            enrich_items._get_publication_window_utc(now),
        )

    @patch.object(enrich_items, "find_many")
    @patch.object(enrich_items, "_get_recently_published_planning_items")
    @patch.object(enrich_items, "datetime", wraps=datetime)
    def test_duplicate_deliveries_and_plans_keep_each_published_version_once(
        self, clock, mock_get_recent_items, mock_find_many
    ):
        clock.now.return_value = _WINTER_WINDOW[1]
        mock_get_recent_items.return_value = [
            {"_id": "selected-plan"},
            {"_id": "additional-plan"},
        ]
        deliveries = {
            "selected-plan": [{"item_id": "story"}, {"item_id": "story"}],
            "additional-plan": [{"item_id": "story"}, {"item_id": "other-story"}],
        }
        versions = {
            "story": [
                {
                    "_id": "story-correction-1",
                    "item_id": "story",
                    "state": "corrected",
                    "versioncreated": _WINTER_WINDOW[0],
                },
                {
                    "_id": "story-correction-2",
                    "item_id": "story",
                    "state": "corrected",
                    "versioncreated": datetime(2026, 1, 15, 1, tzinfo=timezone.utc),
                },
            ],
            "other-story": [
                {
                    "_id": "other-correction",
                    "item_id": "other-story",
                    "state": "corrected",
                    "versioncreated": datetime(2026, 1, 15, 2, tzinfo=timezone.utc),
                },
            ],
        }

        def find_many(resource, lookup, projection):
            if resource == "delivery":
                return deliveries[lookup["planning_id"]]
            return versions[lookup["item_id"]]

        mock_find_many.side_effect = find_many

        result = enrich_items.enrich_oikaisut_korjaukset_for_export(
            [{"_id": "selected-plan"}]
        )

        mock_get_recent_items.assert_called_once_with(_WINTER_WINDOW)
        published_lookups = [
            record
            for record in mock_find_many.call_args_list
            if record.args[0] == "published"
        ]
        self.assertEqual(
            ["story", "story", "story", "other-story"],
            [record.args[1]["item_id"] for record in published_lookups],
        )
        for record in published_lookups:
            self.assertEqual(1, record.kwargs["projection"]["_id"])
        self.assertEqual(
            [
                ("selected-plan", "story-correction-1"),
                ("selected-plan", "story-correction-2"),
                ("additional-plan", "other-correction"),
            ],
            [
                (row["_id"], row["corrected_published_item"]["_id"])
                for row in result["korjaukset"]
            ],
        )

    @patch.object(enrich_items, "find_many")
    @patch.object(enrich_items, "_get_recently_published_planning_items")
    @patch.object(enrich_items, "datetime", wraps=datetime)
    def test_old_oikaisu_does_not_hide_recent_korjaus_on_selected_plan(
        self, clock, mock_get_recent_items, mock_find_many
    ):
        clock.now.return_value = _WINTER_WINDOW[1]
        mock_get_recent_items.return_value = [{"_id": "selected-plan"}]
        notice = {
            "_id": "old-oikaisu",
            "state": "published",
            "genre": [{"qcode": "sttgenre:11"}],
            "firstpublished": datetime(2026, 1, 13, 12, tzinfo=timezone.utc),
        }
        correction = {
            "_id": "recent-korjaus",
            "state": "corrected",
            "versioncreated": _WINTER_WINDOW[0],
        }

        def find_many(resource, lookup, projection):
            if resource == "delivery":
                return [{"item_id": "notice"}, {"item_id": "story"}]
            if lookup["item_id"] == "story":
                return [correction]
            published_window = lookup["$or"][1].get("firstpublished")
            return [] if published_window else [notice]

        mock_find_many.side_effect = find_many

        result = enrich_items.enrich_oikaisut_korjaukset_for_export(
            [{"_id": "selected-plan"}]
        )

        self.assertEqual(
            {
                "oikaisut": [
                    {"_id": "selected-plan", "corrected_published_item": notice}
                ],
                "korjaukset": [
                    {"_id": "selected-plan", "corrected_published_item": correction}
                ],
            },
            result,
        )

    @patch.object(enrich_items, "_group_items_by_type")
    @patch.object(enrich_items, "_get_recently_published_planning_items")
    @patch.object(enrich_items, "datetime", wraps=datetime)
    def test_enrich_uses_recent_items_when_selection_is_empty(
        self,
        clock,
        mock_get_recent_items,
        mock_group_items_by_type,
    ):
        clock.now.return_value = _WINTER_WINDOW[1]
        mock_get_recent_items.return_value = [{"_id": "late-1"}]
        row = {"_id": "late-1", "corrected_published_item": {"_id": "notice"}}
        mock_group_items_by_type.side_effect = lambda items, *args: {
            "oikaisut": [row] if items else [],
            "korjaukset": [],
        }

        result = enrich_items.enrich_oikaisut_korjaukset_for_export([])

        mock_get_recent_items.assert_called_once_with(_WINTER_WINDOW)
        self.assertEqual(
            {"oikaisut": [row], "korjaukset": []},
            result,
        )
        mock_group_items_by_type.assert_any_call([{"_id": "late-1"}], _WINTER_WINDOW)

    @patch.object(mongo_helpers, "get_current_async_app")
    @patch.object(mongo_helpers, "find_many")
    @patch.object(enrich_items, "find_many")
    @patch.object(enrich_items, "datetime", wraps=datetime)
    def test_recent_publication_lookup_includes_unselected_planning_dates(
        self, clock, mock_find_related, mock_find_planning, mock_get_app
    ):
        start, end = _WINTER_WINDOW
        clock.now.return_value = end
        publication_filter = {
            "profile": {"$ne": "nettiuutinen"},
            "$or": [
                {"state": "corrected", "versioncreated": {"$gte": start, "$lt": end}},
                {
                    "state": {"$ne": "corrected"},
                    "genre.qcode": "sttgenre:11",
                    "firstpublished": {"$gte": start, "$lt": end},
                },
            ],
        }
        collection = (
            mock_get_app.return_value.wsgi.data.get_mongo_collection.return_value
        )
        oikaisu_plan = {
            "_id": "oikaisu",
            "planning_date": datetime(2026, 1, 12, tzinfo=timezone.utc),
        }
        korjaus_plan = {
            "_id": "korjaus",
            "planning_date": datetime(2026, 1, 16, tzinfo=timezone.utc),
        }
        collection.aggregate.return_value = [{"_id": "oikaisu"}, {"_id": "korjaus"}]
        mock_find_planning.return_value = [oikaisu_plan.copy(), korjaus_plan.copy()]
        oikaisu = {
            "state": "published",
            "genre": [{"qcode": "sttgenre:11"}],
            "firstpublished": start,
        }
        corrected = {
            "state": "corrected",
            "firstpublished": datetime(2026, 1, 14, 16, tzinfo=timezone.utc),
            "versioncreated": datetime(2026, 1, 15, 1, tzinfo=timezone.utc),
        }
        mock_find_related.side_effect = [
            [],
            [{"item_id": "notice"}],
            [oikaisu],
            [{"item_id": "story"}],
            [corrected],
        ]

        result = enrich_items.enrich_oikaisut_korjaukset_for_export(
            [
                {
                    "_id": "selected",
                    "planning_date": datetime(2026, 2, 14, tzinfo=timezone.utc),
                }
            ]
        )

        self.assertEqual(
            {"$match": publication_filter}, collection.aggregate.call_args.args[0][0]
        )
        self.assertEqual(
            ("planning", {"_id": {"$in": ["oikaisu", "korjaus"]}}),
            mock_find_planning.call_args.args,
        )
        published_lookups = [
            record
            for record in mock_find_related.call_args_list
            if record.args[0] == "published"
        ]
        self.assertEqual(
            [
                {"item_id": "notice", **publication_filter},
                {"item_id": "story", **publication_filter},
            ],
            [record.args[1] for record in published_lookups],
        )
        self.assertEqual(1, published_lookups[1].kwargs["projection"]["versioncreated"])
        self.assertEqual(
            [{**oikaisu_plan, "corrected_published_item": oikaisu}], result["oikaisut"]
        )
        self.assertEqual(
            [{**korjaus_plan, "corrected_published_item": corrected}],
            result["korjaukset"],
        )


if __name__ == "__main__":
    unittest.main()
