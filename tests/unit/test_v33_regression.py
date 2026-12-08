"""
Phase 6 regression tests: build_catalog + build_profiles against the live v33 data.

These tests require the cached data file at data/raw/fedramp-consolidated-rules.json.
They are skipped automatically when that file is absent (network unavailable or not yet
downloaded). To populate the cache run: load_rules(refresh=True).

Counts verified against the FedRAMP CR26 v33 schema change doc and the actual v33
data file (GitHub main, acquired 2026-12-08).
"""

import json
import os
import sys

import pytest

_tests_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_repo_root  = os.path.dirname(_tests_dir)
sys.path.insert(0, os.path.join(_repo_root, "src"))

import frr2oscal
from frr2oscal import SOURCE_LOCAL, build_catalog, build_profiles, load_rules


# ---------------------------------------------------------------------------
# Module-level fixture: build once per session, reuse across all test classes.
# ---------------------------------------------------------------------------

pytestmark = pytest.mark.skipif(
    not os.path.isfile(SOURCE_LOCAL),
    reason="v33 data file not cached; run load_rules(refresh=True) to download",
)


@pytest.fixture(scope="module")
def v33_build():
    """Return (data, catalog, profiles) built from the cached v33 data."""
    data, _ = load_rules()
    cat = build_catalog(data)
    profiles = build_profiles(data)
    return data, cat, profiles


# ---------------------------------------------------------------------------
# Catalog shape
# ---------------------------------------------------------------------------

class TestCatalogShape:
    def test_total_control_count(self, v33_build):
        _, _, _ = v33_build
        assert frr2oscal._STATS["controls"] == 289

    def test_no_unhandled_keys(self, v33_build):
        assert frr2oscal.UNHANDLED == []

    def test_catalog_groups_created(self, v33_build):
        assert frr2oscal._STATS["groups"] > 0


# ---------------------------------------------------------------------------
# Rule inventory: v33 adds 3, removes 5 vs Nov 2 baseline
# ---------------------------------------------------------------------------

class TestRuleInventory:
    def _all_ids(self, cat):
        raw = json.loads(cat.dumps("json"))
        ids = set()
        def collect(groups):
            for g in groups:
                for c in g.get("controls", []):
                    ids.add(c["id"])
                    collect(c.get("controls", []))
                collect(g.get("groups", []))
        collect(raw.get("catalog", {}).get("groups", []))
        return ids

    @pytest.mark.parametrize("rule_id", ["CDS-TRC-NAA", "CDS-TRC-NDA", "FRC-CLA-KSI"])
    def test_added_rule_ids_present(self, v33_build, rule_id):
        _, cat, _ = v33_build
        assert rule_id in self._all_ids(cat), f"{rule_id} missing from catalog"

    @pytest.mark.parametrize("rule_id", [
        "FRC-CLA-MFR", "FRC-CLA-RFR", "FRC-CLA-OFR", "FRC-CLA-IVV", "CDS-UTC-AAD"
    ])
    def test_removed_rule_ids_absent(self, v33_build, rule_id):
        _, cat, _ = v33_build
        assert rule_id not in self._all_ids(cat), f"{rule_id} unexpectedly in catalog"


# ---------------------------------------------------------------------------
# Applicable field: exactly 23 class-level entries carry explicit applicable flag
# ---------------------------------------------------------------------------

class TestApplicableEntries:
    def _count_applicable(self, data):
        frr_data = data.get("FRR", {})
        count = 0
        def scan(obj):
            nonlocal count
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k == "varies_by_class" and isinstance(v, dict):
                        for cls_data in v.values():
                            if isinstance(cls_data, dict) and "applicable" in cls_data:
                                count += 1
                    scan(v)
            elif isinstance(obj, list):
                for item in obj:
                    scan(item)
        scan(frr_data)
        return count

    def test_applicable_field_count(self, v33_build):
        data, _, _ = v33_build
        assert self._count_applicable(data) == 23

    def test_applicable_false_excludes_from_20x_a(self, v33_build):
        data, _, _ = v33_build
        frr_data = data.get("FRR", {})
        profile_a = frr2oscal._PROFILE_FRR.get("20X-A", set())

        def scan(obj):
            if isinstance(obj, dict):
                for section, section_data in obj.items():
                    if isinstance(section_data, dict) and "data" in section_data:
                        for path_scope, cats in section_data["data"].items():
                            if isinstance(cats, dict):
                                for cat, rules in cats.items():
                                    for rule_id, rule_data in rules.items():
                                        if isinstance(rule_data, dict):
                                            vbc = rule_data.get("varies_by_class", {})
                                            cls_a = vbc.get("a", {})
                                            if isinstance(cls_a, dict) and cls_a.get("applicable") is False:
                                                assert rule_id not in profile_a, (
                                                    f"{rule_id} has applicable=False for class A "
                                                    f"but appears in 20X-A profile"
                                                )
        scan(frr_data)

    def test_applicable_true_includes_in_20x_a(self, v33_build):
        data, _, _ = v33_build
        frr_data = data.get("FRR", {})
        profile_a = frr2oscal._PROFILE_FRR.get("20X-A", set())

        def scan(obj):
            if isinstance(obj, dict):
                for section, section_data in obj.items():
                    if isinstance(section_data, dict) and "data" in section_data:
                        for path_scope, cats in section_data["data"].items():
                            if path_scope != "rev5" and isinstance(cats, dict):
                                for cat, rules in cats.items():
                                    for rule_id, rule_data in rules.items():
                                        if isinstance(rule_data, dict):
                                            vbc = rule_data.get("varies_by_class", {})
                                            cls_a = vbc.get("a", {})
                                            if isinstance(cls_a, dict) and cls_a.get("applicable") is True:
                                                assert rule_id in profile_a, (
                                                    f"{rule_id} has applicable=True for class A "
                                                    f"but is absent from 20X-A profile"
                                                )
        scan(frr_data)


# ---------------------------------------------------------------------------
# Profile control counts
# ---------------------------------------------------------------------------

class TestProfileCounts:
    def _frr_count(self, profile):
        """Return the count of with-ids in the first import's include-controls."""
        raw = json.loads(profile.dumps("json"))
        for imp in raw.get("profile", {}).get("imports", []):
            for entry in imp.get("include-controls", []):
                if "with-ids" in entry:
                    return len(entry["with-ids"])
        return 0

    def test_20x_a_control_count(self, v33_build):
        _, _, profiles = v33_build
        assert self._frr_count(profiles["20X-A"]) == 168

    def test_20x_b_control_count(self, v33_build):
        _, _, profiles = v33_build
        assert self._frr_count(profiles["20X-B"]) == 274

    def test_20x_c_control_count(self, v33_build):
        _, _, profiles = v33_build
        assert self._frr_count(profiles["20X-C"]) == 274

    def test_rev5_tailoring_control_count(self, v33_build):
        _, _, profiles = v33_build
        assert self._frr_count(profiles["Rev5-Tailoring"]) == 409

    def test_rev5_b_frr_count(self, v33_build):
        _, _, profiles = v33_build
        assert self._frr_count(profiles["Rev5-B"]) == 232

    def test_rev5_c_frr_count(self, v33_build):
        _, _, profiles = v33_build
        assert self._frr_count(profiles["Rev5-C"]) == 232

    def test_rev5_d_frr_count(self, v33_build):
        _, _, profiles = v33_build
        assert self._frr_count(profiles["Rev5-D"]) == 232

    def test_all_seven_profiles_built(self, v33_build):
        _, _, profiles = v33_build
        expected = {"20X-A", "20X-B", "20X-C", "Rev5-Tailoring", "Rev5-B", "Rev5-C", "Rev5-D"}
        assert set(profiles.keys()) == expected


# ---------------------------------------------------------------------------
# Class-alter coverage
# ---------------------------------------------------------------------------

class TestClassAlters:
    def test_class_alters_control_count(self, v33_build):
        assert len(frr2oscal._CLASS_ALTERS) == 78

    def test_20x_a_has_fewer_alters_than_20x_b(self, v33_build):
        _, _, profiles = v33_build
        def alter_count(p):
            return len(json.loads(p.dumps("json"))
                       .get("profile", {}).get("modify", {}).get("alters", []))
        assert alter_count(profiles["20X-A"]) < alter_count(profiles["20X-B"])
