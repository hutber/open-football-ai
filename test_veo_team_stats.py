import unittest

import veo_stats

JAMIE = "a" * 32


class TeamTotals(unittest.TestCase):
    def rows(self):
        return [
            ("Purple", JAMIE, "pass_complete", "unknown", False, "interception", "foot"),
            ("Purple", JAMIE, "pass_missed", "unknown", True, None, "upper"),
            ("Purple", "Purple 8", "touch", "won", False, "tackle", "foot"),
            ("Purple", "1234", "touch", "unknown", False, None, "foot"),
            ("Red", "5678", "pass_complete", "unknown", False, None, "foot"),
        ]

    def test_counts_each_team(self):
        purple, red = veo_stats.team_totals(self.rows())["teams"]
        self.assertEqual((purple["kit"], purple["touches"], purple["passes"]), ("Purple", 4, 2))
        self.assertEqual((purple["accuracy"], purple["tackles"], purple["interceptions"]), (50, 1, 1))
        self.assertEqual((purple["headers"], purple["losses"], purple["share"]), (1, 1, 80))
        self.assertEqual((red["touches"], red["accuracy"], red["share"]), (1, 100, 20))

    def test_players_are_saved_people_or_shirt_numbers(self):
        table = veo_stats.team_totals(self.rows())
        self.assertEqual(set(table["players"]), {JAMIE, "Purple 8"})
        self.assertEqual(table["players"][JAMIE]["passes"], 2)
        # A track nobody could name counts for the team only.
        self.assertEqual(table["teams"][0]["named"], 75)
        self.assertEqual(table["teams"][1]["named"], 0)

    def test_no_passes_gives_no_accuracy(self):
        table = veo_stats.team_totals([("Red", "Red 4", "touch", "unknown", False, None, "foot")])
        self.assertIsNone(table["players"]["Red 4"]["accuracy"])

    def test_nothing_analysed(self):
        self.assertEqual(veo_stats.team_totals([]), dict(teams=[], players={}))


if __name__ == "__main__":
    unittest.main()
