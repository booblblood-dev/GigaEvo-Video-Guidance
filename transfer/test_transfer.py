"""Independent cross-checks of the archived transfer run. Standard library only."""
from collections import Counter, defaultdict
import unittest

from analyze import build
from validate_transfer import HERE, check_row, read, rows


def exact_quantiles(deltas):
    """Count all ordered resamples, keeping linked observations in one scene together."""
    counts = Counter(deltas)
    n = len(deltas)
    mass = {0: 1}
    for _ in range(n):
        tmp = Counter()
        for prior, paths in mass.items():
            for value, multiplicity in counts.items():
                tmp[prior + value] += paths * multiplicity
        mass = tmp
    assert sum(mass.values()) == n**n

    def quantile(numerator):
        cumulative = 0
        for delta, paths in sorted(mass.items()):
            cumulative += paths
            if 40*cumulative >= numerator*n**n:
                return round(100*delta/(3*n), 6)

    return quantile(1), quantile(39)


class TransferTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = HERE / "data"
        cls.rows = rows(cls.data / "episodes.csv")
        cls.summary = build(cls.data)["transfer"]

    def test_primary_from_distances(self):
        # Reconstruct the binary outcome independently of all success fields.
        by_scene = defaultdict(Counter)
        by_pair = defaultdict(dict)
        for row in self.rows:
            key = row["scene"], row["search_seed"]
            arm = row["arm"]
            self.assertNotIn(arm, by_pair[key])
            win = int(float(row["audit_cube_base_xy_m"]) < 0.6)
            by_scene[key[0]][arm] += win
            by_pair[key][arm] = win
        self.assertEqual(len(by_pair), 300)
        self.assertEqual(len(by_scene), 100)
        table = Counter((r["A"], r["K"]) for r in by_pair.values())
        self.assertEqual(table, {(1, 1): 99, (1, 0): 23, (0, 1): 58, (0, 0): 120})
        impact = [r["K"] - r["A"] for r in by_scene.values()]
        main = self.summary["primary"]
        self.assertEqual(sum(impact), table[0, 1] - table[1, 0])
        self.assertEqual(sum(impact), main["net"])
        for arm, field in (("A", "standard"), ("K", "video")):
            coverage = [sum(x[arm] >= i for x in by_scene.values()) for i in (1, 2, 3)]
            reported = self.summary["coverage_at_least"]
            self.assertEqual(coverage, [reported[str(i)][field] for i in (1, 2, 3)])
            self.assertEqual(sum(coverage), main[field])
        ci = main["ci95"]
        # The finite random sample agrees with the exact two percentiles for this dataset.
        self.assertEqual(exact_quantiles(impact), (ci["lower_pp"], ci["upper_pp"]))

    def test_distance_groups(self):
        rr = rows(self.data / "scenes.csv")
        self.assertEqual([int(r["distance_rank"]) for r in rr], list(range(1, 101)))
        self.assertEqual(rr, sorted(rr, key=lambda x: (float(x["initial_distance_m"]), int(x["scene"]))))
        for label, subset in (("near", rr[:50]), ("far", rr[50:]),
                              ("fixed_far", [r for r in rr if float(r["initial_distance_m"]) >= .837575])):
            for field in ("standard", "video"):
                self.assertEqual(sum(int(r[field]) for r in subset), self.summary["distance"][label][field])

    def test_invalid_records_are_rejected(self):
        record = next(r for r in self.rows if r["success"] == "0")
        tag = record["id"]
        pkg = read(HERE / "protocol.json")["design"]["programs"][tag]
        receipt = read(self.data / "audit.json")["programs"][tag]
        check_row(record, tag, pkg, receipt)
        for key, value in [("attempt", "1"), ("sandbox", ""), ("rgb_verified", "0"),
                           ("audit_cube_base_xy_m", "0.5"), ("success", "1"), ("steps", "99"),
                           ("candidate_sha256", "0"*64), ("request_id", "")]:
            with self.subTest(key=key):
                altered = dict(record)
                altered[key] = value
                with self.assertRaises(AssertionError):
                    check_row(altered, tag, pkg, receipt)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Enable assertions")
    unittest.main()
