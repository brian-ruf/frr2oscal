"""
Converts FedRAMP's consolidated rules JSON to an OSCAL catalog and seven
supporting OSCAL profiles (20X-A/B/C/D and Rev5-B/C/D). Progress and a
summary are printed while the catalog is built; pass --silent to suppress
those messages. Pass --refresh to force a fresh download of the source JSON
even when a local copy exists.

The source JSON is cached locally in data/raw/ on first download and reused
on subsequent runs to avoid repeated network requests.  A companion
``fedramp-consolidated-rules_details.json`` file is written alongside the
cached JSON on every successful download, recording the GitHub Last-Modified
timestamp and the local acquisition time; it is loaded on subsequent runs so
that provenance data is always available regardless of whether a fresh
download was performed.

Source: https://github.com/FedRAMP/rules

Constants:
    SOURCE_URL (str): Remote URL for the FedRAMP consolidated-rules JSON.
    ALTERNATE_URL (str): Alternate (human-facing) FedRAMP URL added to metadata links.
    SOURCE_LOCAL (str): Local cache path for the downloaded JSON.
    SOURCE_DETAILS (str): Local cache path for the companion provenance JSON.
    FRR_NS (str): FedRAMP namespace URI used in OSCAL props.
    MERMAID_INK_URL (str): mermaid.ink API URL template used to render Mermaid diagrams
        as SVG. The placeholder ``{encoded}`` is replaced with the base64url-encoded
        Mermaid source text at call time.
    NIST_800_53_REV5_URL (str): NIST SP 800-53 Rev 5 OSCAL catalog URL (GitHub raw).
    NIST_800_53_REV5_DOI_URL (str): NIST SP 800-53 Rev 5 canonical DOI URL.
    CATALOG_HREF (str): Default relative href for the FedRAMP OSCAL catalog,
        used as the import href in profile statements when no override is supplied.
    TAILORING_PROFILE_NAME (str): Key and filename stem for the Rev5 tailoring profile.
    TAILORING_HREF (str): Default relative href for the Rev5 tailoring profile,
        used as the import href in Rev5 class-profile statements when no override is supplied.
    NIST_LOCAL (str): Local cache path for the downloaded NIST SP 800-53 Rev 5 catalog.
    OSCAL_OUTPUT_DIR (str): Root output directory for all generated OSCAL files.
    CATALOG_FILENAME (str): Base filename stem (no extension) for the OSCAL catalog.
    TAILORING_FILENAME (str): Base filename stem (no extension) for the Rev5 tailoring profile.
    OUTPUT_FORMATS (tuple): Supported output formats; a subfolder is created per format.
    PROFILE_NAMES (tuple): Ordered class-based profile identifiers (7 total).
        The Rev5 tailoring profile is produced alongside these but not listed here.
    AUDIENCE_FOLDERS (dict): Maps each source-data ``affects`` value to its output
        subfolder name within a format directory (e.g. ``"Providers" → "provider"``).
    AUDIENCE_ROLES (dict): Maps each source-data ``affects`` value to the singular
        role name used in audience-specific profile titles (e.g. ``"Providers" → "Provider"``).
    UNHANDLED_OUTPUT (str): Path to write any unrecognized rule keys.
    CYBERCRAFT_NAMESPACE (str): Cybercraft extension namespace URI used in OSCAL props.
    DOCUMENT_ID_SCHEME (str): Scheme URI written to every generated document's
        ``metadata.document-ids`` entry (``"http://cybercraft.app"``).
    DOCUMENT_ID_NAMESPACE (uuid.UUID): Namespace for the version 5 UUIDs used as
        document identifiers; derived as ``uuid5(NAMESPACE_URL, DOCUMENT_ID_SCHEME)``.
    IMPORT_IDENTIFIER_PROP (str): Name of the prop (in CYBERCRAFT_NAMESPACE) added to
        a profile's back-matter import resource to carry the imported document's ID.
"""

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from oscal import Catalog, Profile

SOURCE_URL = "https://raw.githubusercontent.com/FedRAMP/rules/main/fedramp-consolidated-rules.json"
ALTERNATE_URL = "https://www.fedramp.gov/2026/"

# Stable UUIDs for the four catalog parties.
_PARTY_UUID_FEDRAMP = "aaaaaaaa-0000-4000-a000-000000000001"
_PARTY_UUID_CSP     = "aaaaaaaa-0000-4000-a000-000000000002"
_PARTY_UUID_AO      = "aaaaaaaa-0000-4000-a000-000000000003"
_PARTY_UUID_AGENCY  = "aaaaaaaa-0000-4000-a000-000000000004"
SOURCE_LOCAL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "raw", "fedramp-consolidated-rules.json",
)
SOURCE_DETAILS = os.path.splitext(SOURCE_LOCAL)[0] + "_details.json"

FRR_NS = "http://fedramp.gov/ns/oscal"
CYBERCRAFT_NAMESPACE = "http://cybercraft.app/ns/oscal"

MERMAID_INK_URL = "https://mermaid.ink/svg/{encoded}"

# Stable UUID namespace for deterministic flow-diagram resource UUIDs.
_FLOW_UUID_NAMESPACE = uuid.UUID("a89f0000-0000-4000-a000-000000000001")

NIST_800_53_REV5_URL = (
    "https://raw.githubusercontent.com/usnistgov/oscal-content"
    "/refs/heads/main/nist.gov/SP800-53/rev5/json/NIST_SP-800-53_rev5_catalog.json"
)
NIST_800_53_REV5_DOI_URL = "https://doi.org/10.6028/NIST.SP.800-53r5"

# Stable UUID for the catalog back-matter resource referencing NIST SP 800-53 Rev 5.
_NIST_800_53_REV5_RESOURCE_UUID = "ffffffff-0000-4000-a000-000000000001"

CATALOG_HREF = "FedRAMP_2026_OSCAL_catalog.json"

TAILORING_PROFILE_NAME = "Rev5-Tailoring"
TAILORING_HREF = "FedRAMP_2026_OSCAL_profile_Rev5-Tailoring.json"

NIST_LOCAL = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "raw", "NIST_SP-800-53_rev5_catalog.json",
)

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OSCAL_OUTPUT_DIR = os.path.join(_BASE_DIR, "data", "OSCAL")
CATALOG_FILENAME   = "FedRAMP_2026_OSCAL_catalog"
TAILORING_FILENAME = f"FedRAMP_2026_OSCAL_profile_{TAILORING_PROFILE_NAME}"
OUTPUT_FORMATS = ("json", "xml", "yaml")

# PROFILE_NAMES lists the seven class-based profiles tracked in _PROFILE_FRR/_PROFILE_NIST.
# The eighth profile (Rev5-Tailoring) is derived from the union of the Rev5 NIST sets and
# is not tracked separately.
PROFILE_NAMES = ("20X-A", "20X-B", "20X-C", "20X-D", "Rev5-B", "Rev5-C", "Rev5-D")

# Maps source-data 'affects' values to their output subfolder names within a format directory.
AUDIENCE_FOLDERS: dict = {
    "Providers": "provider",
    "Assessors": "assessor",
    "Agencies":  "agency",
    "FedRAMP":   "fedramp",
    "Advisors":  "advisor",
}

# Maps source-data 'affects' values to the role name used in audience-specific profile titles.
AUDIENCE_ROLES: dict = {
    "Providers": "Provider",
    "Assessors": "Assessor",
    "Agencies":  "Agency",
    "FedRAMP":   "PMO",
    "Advisors":  "Advisor",
}

# Maps the path prefix of a class-based profile key to the path label used in titles.
_PROFILE_PATH_LABELS: dict = {"20X": "20x", "Rev5": "Rev 5"}

# Document identifiers: every generated document gets a stable v5 UUID derived from
# its filename stem, so the same document carries the same ID in every format and run.
DOCUMENT_ID_SCHEME = "http://cybercraft.app"
DOCUMENT_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, DOCUMENT_ID_SCHEME)
IMPORT_IDENTIFIER_PROP = "import-identifier"

# In-memory record of assigned document IDs: filename stem → identifier.
_DOCUMENT_IDS: dict = {}

UNHANDLED: list = []

UNHANDLED_OUTPUT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "interim", "unhandled.json",
)

# Keys consumed by each processing function; anything else is unhandled.
_HANDLED_RULE_KEYS = frozenset({
    "name", "statement", "danger", "notes", "note",
    "related", "force", "affects", "artifacts",
    "corrective_actions", "examples", "schema", "following_information", "updated",
    "following_information_bullets", "reference", "reference_url",
    "effective_date", "timeframe_type", "timeframe_num",
    "timeframe_num_min", "timeframe_num_max",
    "notification", "terms",
    "controls",
})
_HANDLED_VARIES_RULE_KEYS = frozenset({
    "name", "related", "affects", "varies_by_class",
    "note", "notes",
    "statement", "force", "artifacts", "danger",
    "corrective_actions", "examples", "schema", "following_information", "updated",
    "following_information_bullets", "reference", "reference_url",
    "effective_date", "timeframe_type", "timeframe_num",
    "timeframe_num_min", "timeframe_num_max",
    "notification", "terms",
    "controls",
})
_HANDLED_CLASS_KEYS = frozenset({
    "statement", "force", "related", "note", "notes", "artifacts",
    "following_information", "corrective_actions", "examples", "schema",
    "rev5_controls_list",
    "following_information_bullets",
    "effective_date", "timeframe_type", "timeframe_num",
    "timeframe_num_min", "timeframe_num_max",
    "pain_timeframes",
    "applicable",
})

_VERBOSE: bool = True
_STATS: dict = {"groups": 0, "controls": 0}

# Profile control-selection tracking — reset by _reset_profile_tracking().
# _PROFILE_FRR:    profile_key → set of FedRAMP catalog control IDs to include.
# _PROFILE_NIST:   profile_key → set of NIST OSCAL control IDs to include (Rev5 only).
# _CTRL_AFFECTS:   control_id → list of audience strings from the source 'affects' field;
#                  used by build_profiles() to build audience-specific profiles.
_PROFILE_FRR: dict = {}
_PROFILE_NIST: dict = {}
_CTRL_AFFECTS: dict = {}

# Class-specific alter data accumulated during catalog build; consumed by
# build_profiles() to emit alter.removes / alter.adds per class profile.
# _CLASS_ALTERS:    control_id → {class_key → class_data dict}
# _PROFILE_CLASSES: profile_classes dict from info.meta.profiles
_CLASS_ALTERS: dict = {}
_PROFILE_CLASSES: dict = {}


# =============================================================================
# I/O helpers
# =============================================================================

def load_rules(
    url: str = SOURCE_URL,
    local_path: str = SOURCE_LOCAL,
    refresh: bool = False,
) -> tuple[dict, dict] | None:
    """Load FedRAMP consolidated rules, downloading to local_path if not cached.

    When refresh is True a fresh download is attempted regardless of whether a
    local copy exists. The download is written to a temporary file first so that
    a failed refresh never corrupts an existing local copy.

    On a successful download the GitHub ``Last-Modified`` response header and
    the local acquisition timestamp are saved to a companion ``_details.json``
    file alongside *local_path*.  On subsequent runs the companion file is
    loaded so that provenance data is always available without re-downloading.

    Args:
        url (str, optional): Remote URL to fetch the rules JSON from.
            Defaults to SOURCE_URL.
        local_path (str, optional): Local file path to cache the downloaded JSON.
            Defaults to SOURCE_LOCAL.
        refresh (bool, optional): When True, attempt to download a new copy even
            if a local file is already present. Defaults to False.

    Returns:
        tuple[dict, dict]: A ``(data, details)`` pair where *data* is the parsed
            rules and *details* contains ``github_last_modified`` and ``acquired``
            keys; or None if the file could not be loaded.
    """
    details_path = os.path.splitext(local_path)[0] + "_details.json"
    has_local = os.path.isfile(local_path)
    has_details = os.path.isfile(details_path)
    details: dict = {}

    if refresh or not has_local or not has_details:
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        tmp_path = local_path + ".tmp"
        print(f"Downloading rules from {url} ...")
        try:
            _tmp_file, headers = urllib.request.urlretrieve(url, tmp_path)
            acquired = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            github_last_modified = headers.get("Last-Modified", "")
            os.replace(tmp_path, local_path)
            has_local = True
            details = {
                "github_last_modified": github_last_modified,
                "acquired": acquired,
            }
            with open(details_path, "w", encoding="utf-8") as fh:
                json.dump(details, fh, indent=2)
            print(f"Saved to {local_path}")
        except urllib.error.HTTPError as exc:
            _remove_if_exists(tmp_path)
            print(f"ERROR: HTTP {exc.code} {exc.reason} — {url}")
            _refresh_fallback_hint(refresh, has_local)
            if not has_local:
                return None
        except urllib.error.URLError as exc:
            _remove_if_exists(tmp_path)
            print(f"ERROR: Could not reach {url} — {exc.reason}")
            _refresh_fallback_hint(refresh, has_local)
            if not has_local:
                return None

    if not details and os.path.isfile(details_path):
        with open(details_path, encoding="utf-8") as fh:
            details = json.load(fh)

    with open(local_path, encoding="utf-8") as f:
        return json.load(f), details


def _remove_if_exists(path: str) -> None:
    """Remove a file if it exists; silently ignore if it does not."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


def _refresh_fallback_hint(refresh: bool, has_local: bool) -> None:
    """Print an advisory when a --refresh download fails but a local copy exists."""
    if refresh and has_local:
        print("A local copy is available. Re-run without --refresh to use it.")


def _emit(msg: str = "", end: str = "\n") -> None:
    """Print msg when verbose mode is active.

    Args:
        msg (str, optional): Text to print. Defaults to empty string.
        end (str, optional): Line terminator passed to print(). Defaults to newline.
    """
    if _VERBOSE:
        print(msg, end=end, flush=True)


def _emit_dot() -> None:
    """Print a single progress dot with no newline when verbose mode is active."""
    if _VERBOSE:
        print(".", end="", flush=True)


def print_metadata(data: dict) -> None:
    """Print the top-level source file info (title, version, last_updated).

    Args:
        data (dict, required): The full parsed FedRAMP consolidated-rules JSON.
    """
    info = data.get("info", {})
    _emit(f"Title:        {info.get('title', '')}")
    _emit(f"Version:      {info.get('version', '')}")
    _emit(f"Last Updated: {info.get('last_updated', '')}")


# =============================================================================
# Shared rule-processing helpers
# =============================================================================

def _date_to_datetime(date_str: str) -> str:
    """Convert a bare date (YYYY-MM-DD) to an OSCAL dateTime-with-timezone string."""
    if date_str and "T" not in date_str:
        return f"{date_str}T00:00:00Z"
    return date_str


def _track_unhandled(obj: dict, handled: frozenset) -> None:
    """Record any keys in obj that are not in handled into the global UNHANDLED list.

    Preserves insertion order and avoids duplicates.

    Args:
        obj (dict, required): Rule or class-variant dict to inspect.
        handled (frozenset, required): Set of key names already processed by the caller.
    """
    for key in obj:
        if key not in handled and key not in UNHANDLED:
            UNHANDLED.append(key)


def _notes_text(rule: dict) -> str:
    """Extract and normalise the notes/note field from a rule dict.

    Both 'note' (str, 58 rules) and 'notes' (list, 24 rules) appear in the
    source data. Returns a single string with entries joined by blank lines,
    or an empty string when neither field is present.

    Args:
        rule (dict, required): Rule or class-variant dict from the FRR JSON source.

    Returns:
        str: Joined notes text, or empty string.
    """
    raw = rule.get("notes") or rule.get("note") or []
    if isinstance(raw, str):
        raw = [raw]
    return "\n\n".join(raw)


def _guidance_part(key: str, content) -> dict:
    """Build a guidance part data dict for examples or schema.

    Returns a plain dict with name, class, title, and prose fields. Callers
    pass these values to catalog.add_part() rather than embedding the dict directly.

    Args:
        key (str, required): Field name ('examples' or 'schema').
        content (required): Field value from the rule dict.

    Returns:
        dict: Dict with keys 'name', 'class', 'title', 'prose'.
    """
    title = key.replace("_", " ").title()
    if key == "schema":
        prose = f"{content.get('name', '')}\n{content.get('url', '')}"
    elif key == "examples":
        blocks = []
        for ex in content:
            lines = []
            if ex.get("id"):
                lines.append(f"**{ex['id']}**")
            if ex.get("key_tests"):
                lines.append("Key tests:")
                lines.extend(f"- {t}" for t in ex["key_tests"])
            if ex.get("examples"):
                lines.append("Examples:")
                lines.extend(f"- {e}" for e in ex["examples"])
            blocks.append("\n".join(lines))
        prose = "\n\n".join(blocks)
    else:
        prose = str(content)
    return {"name": "guidance", "class": key, "title": title, "prose": prose}


def _add_following_information(catalog: Catalog, ctrl_id: str, content) -> None:
    """Add following_information as a numbered-list item child of the statement part.

    The item part is added directly under the control's statement part
    (id={ctrl_id}_smt) with no title. Each string in the content list
    becomes one numbered entry. If no statement part exists the call is a no-op.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        ctrl_id (str, required): ID of the control whose statement receives the item.
        content (list | str, required): The following_information value from the rule dict.
    """
    items = content if isinstance(content, list) else [str(content)]
    if not items:
        return
    prose = "\n".join(f"{i}. {item}" for i, item in enumerate(items, 1))
    catalog.add_part(f"{ctrl_id}_smt", "item", prose=prose)


def _updated_props(rule: dict) -> list:
    """Return a list of 'updated' props from a rule's updated array.

    Each entry in the updated list becomes one prop in the FedRAMP namespace
    with name='updated', value=date-as-datetime, and remarks=comment.

    Args:
        rule (dict, required): Rule or class-variant dict from the FRR JSON source.

    Returns:
        list: List of OSCAL prop dicts (may be empty).
    """
    result = []
    for entry in (rule.get("updated") or []):
        result.append({
            "name": "updated",
            "ns": FRR_NS,
            "value": _date_to_datetime(entry.get("date", "")),
            "remarks": entry.get("comment", ""),
        })
    return result


def _add_artifact_parts(catalog: Catalog, ctrl_id: str, artifacts_dict: dict) -> None:
    """Add assessment-method parts for each scope present in artifacts_dict.

    Uses catalog.add_part() to ensure changes persist in the catalog's internal state.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        ctrl_id (str, required): ID of the control to add parts to.
        artifacts_dict (dict, required): Artifacts dict with optional 'all', '20x', 'rev5' keys.
    """
    for scope in ("all", "20x", "rev5"):
        items = artifacts_dict.get(scope) or []
        if items:
            catalog.add_part(
                ctrl_id,
                "assessment-method",
                props=[
                    {"name": "method", "value": "EXAMINE"},
                    {"name": "path", "value": scope, "ns": FRR_NS},
                ],
                parts=[{"name": "assessment-objects", "prose": a} for a in items],
            )


def _add_following_information_bullets(catalog: Catalog, ctrl_id: str, content) -> None:
    """Add following_information_bullets as an unordered-list item child of the statement part.

    Each string in the content list becomes one bullet entry. The part is added
    under the control's statement part (id={ctrl_id}_smt). If no statement part
    exists the call is a no-op.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        ctrl_id (str, required): ID of the control whose statement receives the item.
        content (list | str, required): The following_information_bullets value from the rule dict.
    """
    items = content if isinstance(content, list) else [str(content)]
    if not items:
        return
    prose = "\n".join(f"- {item}" for item in items)
    catalog.add_part(f"{ctrl_id}_smt", "item", prose=prose)


def _reference_link(rule: dict) -> list:
    """Return a list containing a reference link if reference_url is present.

    The link uses rel='reference'. If a 'reference' text field is also present
    in the same rule dict it is used as the link's text.

    Args:
        rule (dict, required): Rule or class-variant dict from the FRR JSON source.

    Returns:
        list: A one-element list with the link dict, or an empty list.
    """
    url = (rule.get("reference_url") or "").strip()
    if not url:
        return []
    link: dict = {"rel": "reference", "href": url}
    ref_text = (rule.get("reference") or "").strip()
    if ref_text:
        link["text"] = ref_text
    return [link]


def _nist_control_links(rule: dict) -> list:
    """Return links for each NIST SP 800-53 control ID cited in the rule's 'controls' array.

    Each link references the catalog back-matter resource for NIST SP 800-53 Rev 5
    via a UUID fragment href, with the control ID stored in 'resource-fragment'.

    Args:
        rule (dict, required): Rule dict from the FRR JSON source.

    Returns:
        list: List of OSCAL link dicts (may be empty).
    """
    result = []
    for ctrl_id in (rule.get("controls") or []):
        result.append({
            "rel": "related",
            "href": f"#{_NIST_800_53_REV5_RESOURCE_UUID}",
            "resource-fragment": ctrl_id,
            "text": f"NIST SP 800-53 Rev 5 {ctrl_id.upper()}",
        })
    return result


def _extension_props(rule: dict) -> list:
    """Return FedRAMP-namespace props for extension fields in a rule or class-variant dict.

    Handles: effective_date (serialised as JSON when it is an object),
    timeframe_type (string), timeframe_num / timeframe_num_min / timeframe_num_max
    (numbers converted to string).
    Only fields present and non-None in rule are included.

    Args:
        rule (dict, required): Rule or class-variant dict from the FRR JSON source.

    Returns:
        list: List of OSCAL prop dicts in the FedRAMP namespace (may be empty).
    """
    result = []
    for key in (
        "effective_date", "timeframe_type",
        "timeframe_num", "timeframe_num_min", "timeframe_num_max",
    ):
        val = rule.get(key)
        if val is not None:
            str_val = json.dumps(val, ensure_ascii=False) if isinstance(val, dict) else str(val)
            result.append({"name": key, "ns": FRR_NS, "value": str_val})
    return result


def _effective_entry_props(entry: dict, scope: str = "all") -> list:
    """Return FedRAMP-namespace props for an effective_entry dict on an FRR ruleset group.

    All props use the name prefix 'effective-'; the OSCAL 'class' attribute
    distinguishes which cert scope the entry belongs to: 'all' for the top-level
    info.effective block, '20x' for info.20x.effective, and 'rev5' for
    info.rev5.effective.

    Scalar fields map to a single prop each. Boolean fields are serialised as
    'true' or 'false'. Array fields (comments, warnings) are JSON-serialised so
    the entire array is stored in one prop value. Date fields under 'date' are
    converted to OSCAL dateTime format. The nested grace period object produces
    two props ('effective-date-grace-default' and
    'effective-date-grace-until_next_assessment').

    Prop name mapping (class='all' example):
      is                               → effective-is                          (class=all)
      current_status                   → effective-current_status              (class=all)
      signup_url                       → effective-signup_url                  (class=all)
      comments                         → effective-comments  (JSON array)      (class=all)
      warnings                         → effective-warnings  (JSON array)      (class=all)
      date.obtain                      → effective-date-obtain                 (class=all)
      date.maintain                    → effective-date-maintain               (class=all)
      date.optional_adoption           → effective-date-optional_adoption      (class=all)
      date.grace.default               → effective-date-grace-default          (class=all)
      date.grace.until_next_assessment → effective-date-grace-until_next_assessment (class=all)

    Args:
        entry (dict, required): effective_entry dict from an FRR info block.
            Pass an empty dict (or {}) when the entry is absent.
        scope (str, optional): OSCAL prop class value identifying the cert scope.
            One of 'all' (top-level info.effective), '20x', or 'rev5'. Defaults
            to 'all'.

    Returns:
        list: List of OSCAL prop dicts in the FedRAMP namespace (may be empty).
    """
    if not entry:
        return []
    result = []

    for field in ("is", "current_status", "signup_url"):
        val = entry.get(field)
        if val is not None:
            result.append({"name": f"effective-{field}", "ns": FRR_NS, "class": scope, "value": str(val)})

    for field in ("comments", "warnings"):
        val = entry.get(field)
        if val is not None:
            result.append({
                "name": f"effective-{field}",
                "ns": FRR_NS,
                "class": scope,
                "value": json.dumps(val, ensure_ascii=False),
            })

    date = entry.get("date") or {}
    for field in ("obtain", "maintain", "optional_adoption"):
        val = date.get(field)
        if val is not None:
            result.append({
                "name": f"effective-date-{field}",
                "ns": FRR_NS,
                "class": scope,
                "value": _date_to_datetime(val),
            })

    grace = date.get("grace") or {}
    val = grace.get("default")
    if val is not None:
        result.append({
            "name": "effective-date-grace-default",
            "ns": FRR_NS,
            "class": scope,
            "value": _date_to_datetime(val),
        })
    val = grace.get("until_next_assessment")
    if val is not None:
        result.append({
            "name": "effective-date-grace-until_next_assessment",
            "ns": FRR_NS,
            "class": scope,
            "value": str(val).lower(),
        })

    return result


def _add_extra_parts(catalog: Catalog, ctrl_id: str, rule: dict) -> None:
    """Add remediation and supplemental guidance parts for known extra fields.

    Handles: corrective_actions → remediation part (FedRAMP namespace);
    examples, schema → guidance parts with class and title.
    following_information is handled separately by _add_following_information.

    Uses catalog.add_part() to ensure changes persist in the catalog's internal state.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        ctrl_id (str, required): ID of the control to add parts to.
        rule (dict, required): Rule or class-variant dict from the FRR JSON source.
    """
    ca = rule.get("corrective_actions") or []
    if ca:
        catalog.add_part(ctrl_id, "remediation", ns=FRR_NS, prose="\n\n".join(ca))
    for key in ("examples", "schema"):
        content = rule.get(key)
        if content:
            gp = _guidance_part(key, content)
            catalog.add_part(
                ctrl_id, "guidance",
                title=gp["title"],
                prose=gp["prose"],
                part_class=gp["class"],
            )


def _add_notification_parts(catalog: Catalog, ctrl_id: str, rule: dict) -> None:
    """Add notification parts to a control for each entry in the rule's notification list.

    Each notification entry becomes an FRR-namespaced 'notification' part with
    the channel name as prose, party and method as FRR-namespace props, and the
    target URL/email as a link with rel='notification'. An optional 'note' field
    is appended to the part's prose.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        ctrl_id (str, required): ID of the control to add notification parts to.
        rule (dict, required): Rule dict from the FRR JSON source.
    """
    for notif in (rule.get("notification") or []):
        name = notif.get("name", "")
        note = notif.get("note", "")
        prose = f"{name}\n\n{note}".strip() if note else name
        props = []
        if notif.get("party"):
            props.append({"name": "party", "value": notif["party"], "ns": FRR_NS})
        if notif.get("method"):
            props.append({"name": "method", "value": notif["method"], "ns": FRR_NS})
        links = []
        if notif.get("target"):
            links.append({"rel": "notification", "href": notif["target"]})
        catalog.add_part(
            ctrl_id, "notification", ns=FRR_NS, prose=prose,
            props=props, links=links,
        )


# =============================================================================
# Profile tracking helpers
# =============================================================================

def _reset_profile_tracking() -> None:
    """Reset profile control-selection tracking for a fresh catalog build.

    Clears and re-initialises the module-level _PROFILE_FRR, _PROFILE_NIST, and
    _CTRL_AFFECTS dicts so that repeated calls to build_catalog() start from a
    clean state.
    """
    global _PROFILE_FRR, _PROFILE_NIST, _CTRL_AFFECTS, _CLASS_ALTERS
    _PROFILE_FRR = {name: set() for name in PROFILE_NAMES}
    _PROFILE_NIST = {"Rev5-B": set(), "Rev5-C": set(), "Rev5-D": set()}
    _CTRL_AFFECTS = {}
    _CLASS_ALTERS = {}


def _rev5_ctrl_to_oscal(ctrl_id: str) -> str:
    """Convert a rev5_controls_list entry to a NIST OSCAL control ID.

    Conversion rules applied in order:
    1. Lowercase.
    2. Replace ' (' with '.' (enhancement notation).
    3. Replace bare '(' with '.' (defensive).
    4. Remove ')'.
    5. Remove remaining spaces.
    6. Strip leading zeros from each numeric segment (split on '-' then '.').

    Examples:
        AC-01        → ac-1
        AC-02 (01)   → ac-2.1
        AC-06 (01)   → ac-6.1
        AU-03 (01)   → au-3.1
        AC-17 (01)   → ac-17.1

    Args:
        ctrl_id (str, required): Raw control ID from a rev5_controls_list array.

    Returns:
        str: NIST OSCAL control ID (lowercase, no leading zeros, dot-enhanced).
    """
    s = ctrl_id.lower()
    s = s.replace(" (", ".")
    s = s.replace("(", ".")
    s = s.replace(")", "")
    s = s.replace(" ", "")
    parts = s.split("-")
    result = []
    for part in parts:
        subs = part.split(".")
        stripped = []
        for sp in subs:
            try:
                stripped.append(str(int(sp)))
            except ValueError:
                stripped.append(sp)
        result.append(".".join(stripped))
    return "-".join(result)


def _ctl_id_to_oscal(ctl_id: str) -> str:
    """Convert a CTL section control ID to its NIST OSCAL counterpart.

    Conversion rules applied in order:
    1. Lowercase.
    2. Strip leading zeros from each numeric segment (split on '-').
    3. If a second '-' is present, replace it with '.' (the first dash stays).

    Examples:
        AC-06-01  → ac-6.1
        AC-20     → ac-20
        IA-05     → ia-5
        SA-09-05  → sa-9.5
        CM-12-01  → cm-12.1

    Args:
        ctl_id (str, required): Control ID as it appears in the CTL section
            (e.g. 'AC-06-01').

    Returns:
        str: NIST OSCAL control ID (lowercase, no leading zeros, dot for enhancement).
    """
    parts = ctl_id.lower().split("-")
    result = [parts[0]]
    for p in parts[1:]:
        try:
            result.append(str(int(p)))
        except ValueError:
            result.append(p)
    if len(result) == 3:
        return f"{result[0]}-{result[1]}.{result[2]}"
    return "-".join(result)


def _profile_keys_for(
    path: str,
    class_key: str = None,
    applicable_classes: list | None = None,
) -> list:
    """Return the profile keys that should receive a control given path and class.

    For simple controls (no class_key):
    - path 'all'  → all seven profiles
    - path '20x'  → the four 20X profiles
    - path 'rev5' → the three Rev5 profiles

    For class-variant controls (class_key provided):
    - path 'all'  → matching 20X-{class} and Rev5-{class} (if they exist)
    - path '20x'  → matching 20X-{class} only
    - path 'rev5' → matching Rev5-{class} only

    When applicable_classes is a non-empty list the result is further filtered so
    that only profiles whose trailing class letter appears in applicable_classes
    are returned.  An empty list (or None) means no class restriction.

    Args:
        path (str, required): Data scope: 'all', '20x', or 'rev5'.
        class_key (str, optional): Class letter (e.g. 'a', 'b', 'c', 'd').
            When None the control is treated as class-agnostic. Defaults to None.
        applicable_classes (list, optional): Subset-level class restriction from
            info.subsets[key].applicability.classes (e.g. ['B', 'C', 'D']).
            When non-empty, profiles whose class letter is absent from this list
            are excluded. Defaults to None (no restriction).

    Returns:
        list: Profile key strings from PROFILE_NAMES that match the criteria.
    """
    if class_key is None:
        if path == "all":
            result = list(PROFILE_NAMES)
        elif path == "20x":
            result = ["20X-A", "20X-B", "20X-C", "20X-D"]
        else:
            result = ["Rev5-B", "Rev5-C", "Rev5-D"]
    else:
        cls = class_key.upper()
        result = []
        if path in ("all", "20x"):
            key = f"20X-{cls}"
            if key in PROFILE_NAMES:
                result.append(key)
        if path in ("all", "rev5"):
            key = f"Rev5-{cls}"
            if key in PROFILE_NAMES:
                result.append(key)

    if applicable_classes:
        upper = {c.upper() for c in applicable_classes}
        result = [k for k in result if k.rsplit("-", 1)[-1] in upper]

    return result


def _add_frr_to_profiles(
    ctrl_id: str,
    path: str,
    class_key: str = None,
    applicable_classes: list | None = None,
) -> None:
    """Register a FedRAMP catalog control ID in the appropriate profiles.

    Adds ctrl_id to the _PROFILE_FRR set for each profile determined by
    _profile_keys_for(path, class_key, applicable_classes).

    Args:
        ctrl_id (str, required): OSCAL control identifier from the FedRAMP catalog.
        path (str, required): Data scope: 'all', '20x', or 'rev5'.
        class_key (str, optional): Class letter for a varies_by_class variant.
            Defaults to None (class-agnostic).
        applicable_classes (list, optional): Subset-level class restriction from
            info.subsets[key].applicability.classes.  When non-empty, only profiles
            whose class letter is in this list receive the control.
            Defaults to None (no restriction).
    """
    for profile_key in _profile_keys_for(path, class_key, applicable_classes):
        _PROFILE_FRR[profile_key].add(ctrl_id)


def _add_nist_to_profiles(ctrl_id: str, path: str, class_key: str = None) -> None:
    """Register a NIST OSCAL control ID in the appropriate Rev5 profiles.

    Converts ctrl_id with _rev5_ctrl_to_oscal(), then adds it to each
    _PROFILE_NIST set determined by _profile_keys_for(path, class_key) that is
    also a Rev5 profile.

    Args:
        ctrl_id (str, required): Raw control ID from a rev5_controls_list entry
            (e.g. 'AC-02 (01)').
        path (str, required): Data scope: 'all', '20x', or 'rev5'.
        class_key (str, optional): Class letter for a varies_by_class variant.
            Defaults to None (class-agnostic).
    """
    oscal_id = _rev5_ctrl_to_oscal(ctrl_id)
    for profile_key in _profile_keys_for(path, class_key):
        if profile_key in _PROFILE_NIST:
            _PROFILE_NIST[profile_key].add(oscal_id)


def _classes_for_path(path: str) -> list:
    """Return active class keys for a given path, sourced from _PROFILE_CLASSES.

    For '20x' returns the classes listed in info.meta.profiles['20x'].
    For 'rev5' returns the classes listed in info.meta.profiles['rev5'].
    For 'all' returns the union, in order (20x first then rev5), deduped.

    Args:
        path (str, required): Data scope: 'all', '20x', or 'rev5'.

    Returns:
        list: Lowercase class letter strings (e.g. ['a', 'b', 'c', 'd']).
    """
    if path == "20x":
        return [c.lower() for c in (_PROFILE_CLASSES.get("20x") or [])]
    if path == "rev5":
        return [c.lower() for c in (_PROFILE_CLASSES.get("rev5") or [])]
    seen: set = set()
    result: list = []
    for c in (
        [c.lower() for c in (_PROFILE_CLASSES.get("20x") or [])]
        + [c.lower() for c in (_PROFILE_CLASSES.get("rev5") or [])]
    ):
        if c not in seen:
            seen.add(c)
            result.append(c)
    return result


# =============================================================================
# Resolver helpers
# =============================================================================

def resolve_rule(rule: dict, cls: str) -> dict:
    """Return the effective rule dict for a specific class.

    Starts from a copy of *rule* (excluding the ``varies_by_class`` key),
    then applies a whole-field overlay from ``varies_by_class.get(cls, {})``.
    Each field present in the class entry completely replaces the top-level
    value; absent fields inherit from the top level.

    For rules without a ``varies_by_class`` key the rule is returned as-is
    (minus any ``varies_by_class`` key, though none is present).

    Args:
        rule (dict, required): Full rule dict from the FRR JSON source.
        cls (str, required): Class key to resolve for (e.g. ``"a"``, ``"b"``).

    Returns:
        dict: Effective rule dict for the given class.
    """
    base = {k: v for k, v in rule.items() if k != "varies_by_class"}
    override = (rule.get("varies_by_class") or {}).get(cls, {})
    base.update(override)
    return base


def applicable_classes_for(
    rule: dict,
    path: str,
    subset_classes: list | None,
    all_classes_for_path: list,
) -> list:
    """Return the list of class keys for which a varies_by_class rule applies.

    Applicability is determined per class using the following priority:

    1. **Explicit flag**: if ``varies_by_class[cls]`` contains an ``applicable``
       key, its boolean value is used directly.
    2. **Subset restriction**: if *subset_classes* is a non-empty list, only
       classes present in that list are included.
    3. **Default**: if neither source provides guidance, the class is included.

    Only classes present in *all_classes_for_path* are considered; classes
    not in that list are silently ignored even if they appear in
    ``varies_by_class``.

    Args:
        rule (dict, required): Full rule dict (may contain ``varies_by_class``).
        path (str, required): Data scope: ``"all"``, ``"20x"``, or ``"rev5"``.
            Informational only; not used in the calculation.
        subset_classes (list | None, required): Class restriction from
            ``info.subsets[key].applicability.classes`` (e.g. ``["B", "C"]``).
            Pass ``None`` or an empty list when there is no subset restriction.
        all_classes_for_path (list, required): All class keys that have profiles
            for this path (e.g. ``["a", "b", "c"]`` for 20x).  Comparison is
            case-insensitive; elements are returned in lower case.

    Returns:
        list: Applicable class keys in lower case, in the same order as
        *all_classes_for_path*.
    """
    vbc = rule.get("varies_by_class") or {}
    subset_set = {c.lower() for c in (subset_classes or [])}

    result = []
    for cls in (all_classes_for_path or []):
        cls_lower = cls.lower()
        class_data = vbc.get(cls_lower, {})

        if "applicable" in class_data:
            if class_data["applicable"]:
                result.append(cls_lower)
        elif subset_set:
            if cls_lower in subset_set:
                result.append(cls_lower)
        else:
            result.append(cls_lower)

    return result


# =============================================================================
# CTL modify helpers (set-parameters and alter-adds for Rev5 profiles)
# =============================================================================

def _apply_ctl_params(profile: Profile, ctrl_id: str, data: dict) -> None:
    """Apply CTL parameters as set-parameter entries in an OSCAL profile.

    Each entry in data['parameters'] produces one profile.set_parameter() call
    using the parameterId as the OSCAL param-id and value as a single-element
    values list. Entries with a blank parameterId are silently skipped.

    Args:
        profile (Profile, required): The OSCAL profile to mutate.
        ctrl_id (str, required): NIST OSCAL control ID (used for logging only).
        data (dict, required): A CTL control dict or class-variant dict.
    """
    for param in (data.get("parameters") or []):
        pid = (param.get("parameterId") or "").strip()
        val = (param.get("value") or "").strip()
        if pid:
            profile.set_parameter(pid, values=[val] if val else None)


def _apply_ctl_guidance(profile: Profile, ctrl_id: str, data: dict) -> None:
    """Apply CTL guidance strings as an alter.add guidance part in an OSCAL profile.

    Each item in data['guidance'] becomes a line of prose. Lines are joined with
    double newlines. If the list is empty the call is a no-op.

    Args:
        profile (Profile, required): The OSCAL profile to mutate.
        ctrl_id (str, required): NIST OSCAL control ID that the alter targets.
        data (dict, required): A CTL control dict or class-variant dict.
    """
    lines = data.get("guidance") or []
    if not lines:
        return
    prose = "\n\n".join(str(g) for g in lines)
    profile.add_alter_adds(
        ctrl_id,
        position="ending",
        parts=[{"name": "guidance", "prose": prose}],
    )


def _apply_ctl_to_profiles(
    data: dict, tailoring: Profile, rev5_class: dict
) -> list:
    """Process the CTL section and apply modify directives to the right profiles.

    Non-varies controls write set-parameters and guidance alters to the tailoring
    profile. varies_by_class controls write to the matching Rev5 class profile
    (Rev5-B, Rev5-C, or Rev5-D).

    assess_yearly_by_class (dict of cls→bool) is always written to the tailoring
    profile as an assess_yearly prop with a class attribute indicating the Rev5
    class letter (e.g. 'rev5-b'). classData.force (string enum) is written to
    the matching Rev5 class profile as a force prop in the FRR namespace.

    Returns a sorted list of all parameterId values encountered for external
    validation.

    Args:
        data (dict, required): The full parsed FedRAMP consolidated-rules JSON.
        tailoring (Profile, required): The Rev5 tailoring profile to receive
            non-varies CTL modifications.
        rev5_class (dict, required): Mapping of profile key → Profile for the
            three Rev5 class profiles (Rev5-B, Rev5-C, Rev5-D).

    Returns:
        list: Sorted list of unique parameterId strings used across all CTL entries.
    """
    param_ids: set = set()
    ctl = data.get("CTL", {})
    for _fam, controls in ctl.items():
        for ctl_id, ctrl_data in controls.items():
            if not isinstance(ctrl_data, dict):
                continue
            oscal_id = _ctl_id_to_oscal(ctl_id)
            vbc = ctrl_data.get("varies_by_class")

            # assess_yearly_by_class: per-class bool → prop in tailoring profile
            for cls, val in (ctrl_data.get("assess_yearly_by_class") or {}).items():
                tailoring.add_alter_adds(
                    oscal_id,
                    props=[{
                        "name": "assess_yearly",
                        "ns": FRR_NS,
                        "value": "true" if val else "false",
                        "class": f"rev5-{cls.lower()}",
                    }],
                )

            if vbc:
                for class_key, class_data in vbc.items():
                    target = rev5_class.get(f"Rev5-{class_key.upper()}")
                    if target is None:
                        continue
                    for param in (class_data.get("parameters") or []):
                        pid = (param.get("parameterId") or "").strip()
                        if pid:
                            param_ids.add(pid)
                    _apply_ctl_params(target, oscal_id, class_data)
                    _apply_ctl_guidance(target, oscal_id, class_data)
                    # classData.force → prop in Rev5 class profile
                    force_val = class_data.get("force")
                    if force_val:
                        target.add_alter_adds(
                            oscal_id,
                            props=[{"name": "force", "value": force_val, "ns": FRR_NS}],
                        )
            else:
                for param in (ctrl_data.get("parameters") or []):
                    pid = (param.get("parameterId") or "").strip()
                    if pid:
                        param_ids.add(pid)
                _apply_ctl_params(tailoring, oscal_id, ctrl_data)
                _apply_ctl_guidance(tailoring, oscal_id, ctrl_data)
    return sorted(param_ids)


def _collect_ctl_param_ids(data: dict) -> list:
    """Return sorted list of parameterId values from the CTL section without modifying any profile.

    Args:
        data (dict, required): The full parsed FedRAMP consolidated-rules JSON.

    Returns:
        list: Sorted list of unique parameterId strings found in all CTL entries.
    """
    param_ids: set = set()
    ctl = data.get("CTL", {})
    for _fam, controls in ctl.items():
        for _ctl_id, ctrl_data in controls.items():
            if not isinstance(ctrl_data, dict):
                continue
            vbc = ctrl_data.get("varies_by_class")
            if vbc:
                for class_data in vbc.values():
                    for param in (class_data.get("parameters") or []):
                        pid = (param.get("parameterId") or "").strip()
                        if pid:
                            param_ids.add(pid)
            else:
                for param in (ctrl_data.get("parameters") or []):
                    pid = (param.get("parameterId") or "").strip()
                    if pid:
                        param_ids.add(pid)
    return sorted(param_ids)


def _load_nist_param_ids(refresh: bool = False) -> frozenset:
    """Return the set of parameter IDs present in the NIST SP 800-53 Rev 5 catalog.

    Downloads the catalog on first call (or when refresh=True) and caches it
    locally at NIST_LOCAL. Returns an empty frozenset on any I/O or parse error
    so that callers can still run without aborting.

    Args:
        refresh (bool, optional): Force a fresh download even if a local copy
            exists. Defaults to False.

    Returns:
        frozenset: All 'id' values found on 'param' elements within the catalog.
    """
    has_local = os.path.isfile(NIST_LOCAL)
    if refresh or not has_local:
        os.makedirs(os.path.dirname(NIST_LOCAL), exist_ok=True)
        tmp = NIST_LOCAL + ".tmp"
        _emit(f"Downloading NIST catalog from {NIST_800_53_REV5_URL} ...")
        try:
            urllib.request.urlretrieve(NIST_800_53_REV5_URL, tmp)
            os.replace(tmp, NIST_LOCAL)
            has_local = True
            _emit(f"Saved to {NIST_LOCAL}")
        except (urllib.error.HTTPError, urllib.error.URLError, OSError) as exc:
            _remove_if_exists(tmp)
            print(f"WARNING: Could not download NIST catalog — {exc}")
            if not has_local:
                return frozenset()

    try:
        with open(NIST_LOCAL, encoding="utf-8") as f:
            nist = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"WARNING: Could not read NIST catalog — {exc}")
        return frozenset()

    ids: set = set()

    def _collect(obj):
        if isinstance(obj, dict):
            if obj.get("name") == "param" and "id" in obj:
                ids.add(obj["id"])
            # OSCAL JSON: params are under control.params[]
            for param in obj.get("params", []) if isinstance(obj.get("params"), list) else []:
                if isinstance(param, dict) and "id" in param:
                    ids.add(param["id"])
            for v in obj.values():
                _collect(v)
        elif isinstance(obj, list):
            for item in obj:
                _collect(item)

    _collect(nist)
    return frozenset(ids)


# =============================================================================
# FRR section builders
# =============================================================================

def _build_frr_simple_control(
    catalog: Catalog, parent_id: str, ctrl_id: str,
    rule: dict, label: str = "", path: str = "all",
    applicable_classes: list | None = None,
) -> None:
    """Create a single OSCAL control from a rule dict.

    All props and links are passed at creation time. Parts (danger, notes,
    assessment-method, remediation, supplemental guidance) are added afterward
    via catalog.add_part() so they persist in the catalog's internal state.
    Registers the control in the appropriate profiles via _add_frr_to_profiles.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        parent_id (str, required): ID of the parent group for this control.
        ctrl_id (str, required): Identifier for the new control (used as id).
        rule (dict, required): Rule data dict from the FRR JSON source.
        label (str, optional): Label prop value. Defaults to ctrl_id.
        path (str, optional): Data scope ('all', '20x', or 'rev5'). Defaults to 'all'.
        applicable_classes (list, optional): Subset-level class restriction from
            info.subsets[key].applicability.classes.  When non-empty, only profiles
            whose class letter is in this list receive the control.
            Defaults to None (no restriction).
    """
    label = label or ctrl_id

    props = [{"name": "path", "value": path, "ns": FRR_NS}]
    if rule.get("force"):
        props.append({"name": "force", "value": rule["force"], "ns": FRR_NS})
    for affect in (rule.get("affects") or []):
        props.append({"name": "affects", "value": affect, "ns": FRR_NS})
    props.extend(_updated_props(rule))
    props.extend(_extension_props(rule))

    links = [
        {"rel": "related", "href": f"#{rid}"}
        for rid in (rule.get("related") or [])
    ]
    links.extend(_reference_link(rule))
    links.extend(_nist_control_links(rule))

    danger = rule.get("danger", "")
    statement = rule.get("statement", "")
    title = rule.get("name") or label

    control = catalog.create_control(
        parent_id=parent_id,
        id=ctrl_id,
        title=title,
        label=label,
        statements=[statement] if statement else [],
        props=props,
        links=links,
    )
    if control is None:
        return

    _STATS["controls"] += 1
    _emit_dot()
    _CTRL_AFFECTS[ctrl_id] = list(rule.get("affects") or [])
    _add_frr_to_profiles(ctrl_id, path, applicable_classes=applicable_classes)

    if danger:
        catalog.add_part(ctrl_id, "guidance", title="Danger", prose=danger)

    notes = _notes_text(rule)
    if notes:
        catalog.add_part(ctrl_id, "guidance", title="Notes", prose=notes)

    fi = rule.get("following_information")
    if fi:
        _add_following_information(catalog, ctrl_id, fi)

    fib = rule.get("following_information_bullets")
    if fib:
        _add_following_information_bullets(catalog, ctrl_id, fib)

    _add_artifact_parts(catalog, ctrl_id, rule.get("artifacts") or {})
    _add_extra_parts(catalog, ctrl_id, rule)
    _add_notification_parts(catalog, ctrl_id, rule)

    _track_unhandled(rule, _HANDLED_RULE_KEYS)


def _build_frr_varies_control(
    catalog: "Catalog", parent_id: str, rule_id: str, rule: dict,
    path: str = "all", subset_classes: "list | None" = None,
) -> None:
    """Create a single catalog control for a varies_by_class FRR rule.

    The catalog control carries the top-level content (statement, force, etc.).
    Class-specific differences are deferred to profile alters, recorded in
    _CLASS_ALTERS for consumption by build_profiles().

    Per-class applicability is determined via applicable_classes_for():
    explicit 'applicable' flags in varies_by_class take priority, followed by
    subset_classes restriction, then default-include.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        parent_id (str, required): ID of the parent subset group.
        rule_id (str, required): Identifier used as the control's id and label.
        rule (dict, required): Rule dict containing a 'varies_by_class' mapping.
        path (str, optional): Data scope ('all', '20x', or 'rev5'). Defaults to 'all'.
        subset_classes (list | None, optional): Subset-level class restriction from
            info.subsets[key].applicability.classes, passed to applicable_classes_for().
            Defaults to None.
    """
    links = [
        {"rel": "related", "href": f"#{rid}"}
        for rid in (rule.get("related") or [])
    ]
    links.extend(_reference_link(rule))
    links.extend(_nist_control_links(rule))

    props = [{"name": "path", "value": path, "ns": FRR_NS}]
    for affect in (rule.get("affects") or []):
        props.append({"name": "affects", "value": affect, "ns": FRR_NS})
    props.extend(_updated_props(rule))
    props.extend(_extension_props(rule))
    if rule.get("force"):
        props.append({"name": "force", "value": rule["force"], "ns": FRR_NS})

    statement = rule.get("statement", "")
    notes = _notes_text(rule)
    danger = rule.get("danger", "")

    ctrl = catalog.create_control(
        parent_id=parent_id,
        id=rule_id,
        title=rule.get("name", rule_id),
        label=rule_id,
        statements=[statement] if statement else [],
        props=props,
        links=links,
    )
    if ctrl is None:
        return

    _STATS["controls"] += 1
    _emit_dot()
    _CTRL_AFFECTS[rule_id] = list(rule.get("affects") or [])

    if danger:
        catalog.add_part(rule_id, "guidance", title="Danger", prose=danger)

    if notes:
        catalog.add_part(rule_id, "guidance", title="Notes", prose=notes)

    fi = rule.get("following_information")
    if fi:
        _add_following_information(catalog, rule_id, fi)

    fib = rule.get("following_information_bullets")
    if fib:
        _add_following_information_bullets(catalog, rule_id, fib)

    _add_artifact_parts(catalog, rule_id, rule.get("artifacts") or {})
    _add_extra_parts(catalog, rule_id, rule)
    _add_notification_parts(catalog, rule_id, rule)

    applicable = applicable_classes_for(
        rule, path, subset_classes, _classes_for_path(path)
    )
    _add_frr_to_profiles(rule_id, path, applicable_classes=applicable)

    for cls in applicable:
        class_data = (rule.get("varies_by_class") or {}).get(cls, {})
        for fam_ids in (class_data.get("rev5_controls_list") or {}).values():
            for raw_id in fam_ids:
                _add_nist_to_profiles(raw_id, path, cls)
        content = {k: v for k, v in class_data.items() if k not in ("applicable", "rev5_controls_list")}
        if content:
            _CLASS_ALTERS.setdefault(rule_id, {})[cls] = content
        _track_unhandled(class_data, _HANDLED_CLASS_KEYS)

    _track_unhandled(rule, _HANDLED_VARIES_RULE_KEYS)


def _build_frr_control(
    catalog: Catalog, parent_id: str, rule_id: str, rule: dict, path: str = "all",
    applicable_classes: list | None = None,
) -> None:
    """Dispatch to the appropriate builder for a single FRR rule entry.

    Rules with a 'varies_by_class' key become a control whose class variants
    are nested as child controls. All other rules become a single control.

    applicable_classes is passed to _build_frr_simple_control only. For
    varies_by_class rules the class set is determined by the variant keys
    themselves, which already encode per-class applicability.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        parent_id (str, required): ID of the parent group.
        rule_id (str, required): Identifier for this rule.
        rule (dict, required): Rule data dict from the FRR JSON source.
        path (str, optional): Data scope ('all', '20x', or 'rev5'). Defaults to 'all'.
        applicable_classes (list, optional): Subset-level class restriction from
            info.subsets[key].applicability.classes.  Passed through to both
            _build_frr_varies_control (as subset_classes) and
            _build_frr_simple_control. Defaults to None (no restriction).
    """
    if rule.get("varies_by_class"):
        _build_frr_varies_control(
            catalog, parent_id, rule_id, rule, path=path,
            subset_classes=applicable_classes,
        )
    else:
        _build_frr_simple_control(
            catalog, parent_id, rule_id, rule, path=path,
            applicable_classes=applicable_classes,
        )


def _build_frr_subset(
    catalog: Catalog, parent_id: str, frr_key: str,
    subset_key: str, subset_val: dict, path: str = "all",
    existing_groups: set | None = None,
    applicable_classes: list | None = None,
) -> None:
    """Populate a subset group with controls from one FRR data scope entry.

    Controls from all scopes ('all', '20x', 'rev5') are added to the same group
    (id 'FRR-{frr_key}-{subset_key}'). The scope is recorded as a 'path' prop on
    each control. The target group is expected to exist already, having been created
    by _build_frr_subset_groups(). If it was not pre-created (i.e., subset_key was
    absent from info.subsets), a minimal fallback group is created and its ID is
    added to existing_groups to prevent duplicate creation on subsequent scope passes.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        parent_id (str, required): ID of the parent FRR ruleset group.
        frr_key (str, required): Top-level FRR key (e.g. 'AFC').
        subset_key (str, required): Subset key within the scope (e.g. 'FRP').
        subset_val (dict, required): Subset data dict (keyed by rule ID or 'info').
        path (str, optional): Data scope ('all', '20x', or 'rev5'). Defaults to 'all'.
        existing_groups (set | None, optional): Group IDs already created by
            _build_frr_subset_groups(). Updated in-place when a fallback group is
            created so subsequent scope passes for the same key skip re-creation.
            Defaults to None (treated as empty set).
        applicable_classes (list, optional): Subset-level class restriction from
            info.subsets[key].applicability.classes (e.g. ['B', 'C', 'D']).
            Passed to each _build_frr_control call so that simple rules are only
            registered in profiles for the listed classes.  An empty list or None
            means no restriction. Defaults to None.
    """
    if existing_groups is None:
        existing_groups = set()

    base_id = f"FRR-{frr_key}-{subset_key}"

    if base_id not in existing_groups:
        info = subset_val.get("info", {})
        purpose = info.get("purpose", "")
        new_group = catalog.create_control_group(
            parent_id=parent_id,
            id=base_id,
            title=base_id,
            overview=purpose,
        )
        if new_group is None:
            return
        _STATS["groups"] += 1
        existing_groups.add(base_id)

    _emit(f"  {base_id} ", end="")
    for rule_id, rule in subset_val.items():
        if rule_id == "info" or not isinstance(rule, dict):
            continue
        _build_frr_control(
            catalog, base_id, rule_id, rule, path=path,
            applicable_classes=applicable_classes,
        )
    _emit()


def _build_frr_subset_groups(
    catalog: Catalog, group_id: str, info: dict
) -> set:
    """Create a child group for each entry in info['subsets'].

    Each subset entry becomes an OSCAL group whose title is 'SUBSET: {name}'.
    The optional 'description' field populates an 'overview' part. Applicability
    fields (types, paths, classes, affects) are stored as FedRAMP-namespace props.
    These groups establish the container structure that _build_frr_subset() later
    fills with controls.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        group_id (str, required): ID of the parent ruleset group (e.g. 'FRR-AFC').
        info (dict, required): The 'info' block from an FRR ruleset dict.

    Returns:
        set: IDs of the subset groups successfully created.
    """
    subsets = info.get("subsets") or {}
    created: set = set()
    for subset_key, subset_meta in subsets.items():
        if not isinstance(subset_meta, dict):
            continue
        child_id = f"{group_id}-{subset_key}"
        title = subset_meta.get('name', subset_key)
        description = subset_meta.get("description", "")
        applicability = subset_meta.get("applicability") or {}

        props: list = []
        for atype in (applicability.get("types") or []):
            props.append({"name": "applicability-type", "value": atype, "ns": FRR_NS})
        for apath in (applicability.get("paths") or []):
            props.append({"name": "applicability-path", "value": apath, "ns": FRR_NS})
        for aclass in (applicability.get("classes") or []):
            props.append({"name": "applicability-class", "value": aclass, "ns": FRR_NS})
        for affect in (applicability.get("affects") or []):
            props.append({"name": "affects", "value": affect, "ns": FRR_NS})

        child_group = catalog.create_control_group(
            parent_id=group_id,
            id=child_id,
            title=title,
            props=props,
            overview=description,
        )
        if child_group is None:
            continue
        _STATS["groups"] += 1
        created.add(child_id)

    return created


def _infer_group_label(rule_ids: list) -> str | None:
    """Infer a group label from control IDs by stripping their trailing sequence segment.

    Expects each rule ID to have the form ``PREFIX-NNN`` (e.g. ``CDM-AGM-001``).
    Returns the common prefix if every ID in the list agrees; returns None if the
    list is empty, if any ID has no hyphen, or if IDs disagree on the prefix.

    Args:
        rule_ids (list, required): Control IDs from the group's controls.

    Returns:
        str | None: The inferred label prefix, or None if it cannot be determined.
    """
    if not rule_ids:
        return None
    prefixes = set()
    for rid in rule_ids:
        if "-" not in rid:
            return None
        prefixes.add(rid.rsplit("-", 1)[0])
    return prefixes.pop() if len(prefixes) == 1 else None


def _set_group_label(catalog: Catalog, group_id: str, label: str) -> None:
    """Add or update the label prop on an existing catalog group.

    Navigates ``catalog._dict`` directly because no public API exists for
    post-creation prop updates on groups.  Inserts the label prop at position 0
    so it appears first in the props list, consistent with how
    ``create_control_group`` builds new groups with labels.

    Args:
        catalog (Catalog, required): The OSCAL catalog containing the group.
        group_id (str, required): ID of the group to update.
        label (str, required): Label value to set.
    """
    root_groups = catalog._dict.get("catalog", {}).get("groups", [])

    def _find(groups: list) -> dict | None:
        for g in groups:
            if g.get("id") == group_id:
                return g
            found = _find(g.get("groups", []))
            if found is not None:
                return found
        return None

    group = _find(root_groups)
    if group is None:
        return
    props = group.setdefault("props", [])
    for p in props:
        if p.get("name") == "label":
            p["value"] = label
            return
    props.insert(0, {"name": "label", "value": label})


def _add_catalog_contacts(catalog: Catalog) -> None:
    """Add roles, parties, and responsible-parties to the catalog metadata.

    Creates four roles (fedramp, system-owner, assessor, agency), four matching
    parties (FedRAMP PMO, Cloud Service Provider, Assessing Organization,
    Federal Agency), and four responsible-party entries linking each role to its
    party.  Party UUIDs are stable module-level constants.

    Args:
        catalog (Catalog, required): The OSCAL catalog to annotate.
    """
    roles = [
        {"id": "fedramp",      "title": "FedRAMP"},
        {"id": "system-owner", "title": "System Owner"},
        {"id": "assessor",     "title": "Assessor"},
        {"id": "agency",       "title": "Agency"},
    ]
    for role in roles:
        catalog.append_child("metadata/roles", role)

    parties = [
        {
            "uuid": _PARTY_UUID_FEDRAMP,
            "type": "organization",
            "name": "FedRAMP PMO",
            "email-addresses": ["info@fedramp.gov"],
            "links": [{"rel": "website", "href": "https://www.fedramp.gov"}],
        },
        {"uuid": _PARTY_UUID_CSP,    "type": "organization", "name": "Cloud Service Provider"},
        {"uuid": _PARTY_UUID_AO,     "type": "organization", "name": "Assessing Organization"},
        {"uuid": _PARTY_UUID_AGENCY, "type": "organization", "name": "Federal Agency"},
    ]
    for party in parties:
        catalog.append_child("metadata/parties", party)

    resp_parties = [
        {"role-id": "fedramp",      "party-uuids": [_PARTY_UUID_FEDRAMP]},
        {"role-id": "system-owner", "party-uuids": [_PARTY_UUID_CSP]},
        {"role-id": "assessor",     "party-uuids": [_PARTY_UUID_AO]},
        {"role-id": "agency",       "party-uuids": [_PARTY_UUID_AGENCY]},
    ]
    for rp in resp_parties:
        catalog.append_child("metadata/responsible-parties", rp)


def _assert_single_status_prop(props: list, control_id: str) -> None:
    """Raise RuntimeError if a control's props list contains more than one 'status' entry.

    This guard is intended for OSCAL controls only. Multiple status props on a
    single control indicate a logic error where two separate code paths both
    attempted to set status.

    Args:
        props (list, required): The props list of the OSCAL control to inspect.
        control_id (str, required): ID of the control, used in the error message.

    Returns:
        None

    Raises:
        RuntimeError: If more than one prop with name='status' is found.
    """
    count = sum(1 for p in props if p.get("name") == "status")
    if count > 1:
        raise RuntimeError(
            f"Control '{control_id}' has {count} 'status' props; expected at most 1."
        )


def _flow_to_mermaid(flow: dict) -> str:
    """Convert a single flow dict to a Mermaid flowchart string.

    The ``nodes`` dict maps node names to types ('start', 'end', 'decision',
    'process'). Each type is translated to the corresponding Mermaid node shape.
    The ``steps`` list provides directed edges; the optional ``description``
    field on each step becomes an edge label. Nodes referenced in steps but
    absent from ``nodes`` are emitted as unlabelled rectangles. Node names are
    mapped to short safe IDs (N0, N1, …) so that spaces and punctuation in the
    original names do not break the Mermaid syntax.

    Args:
        flow (dict, required): A single flow object from an FRR info.flows array.

    Returns:
        str: Mermaid flowchart source text (``flowchart TD`` direction).
    """
    _shape = {
        "start":    ("([", "])"),
        "end":      ("([", "])"),
        "decision": ("{",  "}"),
        "process":  ("[",  "]"),
    }

    nodes: dict = flow.get("nodes") or {}
    steps: list = flow.get("steps") or []

    node_ids: dict[str, str] = {}
    for i, name in enumerate(nodes):
        node_ids[name] = f"N{i}"
    idx = len(node_ids)
    for step in steps:
        for key in ("from", "to"):
            name = (step.get(key) or "").strip()
            if name and name not in node_ids:
                node_ids[name] = f"N{idx}"
                idx += 1

    lines = ["flowchart TD"]

    declared: set = set()
    for node_name, node_type in nodes.items():
        sid = node_ids[node_name]
        ob, cb = _shape.get(node_type, ("[", "]"))
        label = node_name.replace('"', "#quot;")
        lines.append(f'    {sid}{ob}"{label}"{cb}')
        declared.add(node_name)

    for step in steps:
        for key in ("from", "to"):
            name = (step.get(key) or "").strip()
            if name and name not in declared:
                sid = node_ids[name]
                label = name.replace('"', "#quot;")
                lines.append(f'    {sid}["{label}"]')
                declared.add(name)

    seen: set = set()
    for step in steps:
        from_name = (step.get("from") or "").strip()
        to_name   = (step.get("to")   or "").strip()
        if not from_name or not to_name:
            continue
        desc = (step.get("description") or "").strip()
        from_id = node_ids.get(from_name, "")
        to_id   = node_ids.get(to_name,   "")
        if not from_id or not to_id:
            continue
        if desc:
            escaped = desc.replace('"', "#quot;")
            edge = f'    {from_id} -->|"{escaped}"| {to_id}'
        else:
            edge = f'    {from_id} --> {to_id}'
        if edge not in seen:
            lines.append(edge)
            seen.add(edge)

    return "\n".join(lines)


def _mermaid_to_svg(mermaid_text: str) -> str | None:
    """Render Mermaid diagram source to SVG via the mermaid.ink public API.

    Encodes the source as base64url and calls MERMAID_INK_URL. Returns the
    raw SVG string on success, or None on any network or HTTP error.

    Args:
        mermaid_text (str, required): Mermaid source text (e.g. from _flow_to_mermaid).

    Returns:
        str | None: SVG markup string, or None if rendering failed.
    """
    encoded = base64.urlsafe_b64encode(mermaid_text.encode("utf-8")).decode("ascii")
    url = MERMAID_INK_URL.format(encoded=encoded)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "frr2oscal/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8")
    except (urllib.error.HTTPError, urllib.error.URLError, OSError) as exc:
        print(f"WARNING: Could not render Mermaid diagram — {exc}")
        return None


def _add_flow_resources(
    catalog: Catalog, flows: list, frr_key: str, scope: str = ""
) -> list:
    """Convert a flows list to SVG back-matter resources and return diagram link dicts.

    For each flow, the JSON is converted to Mermaid text, rendered to SVG via
    _mermaid_to_svg, and stored as a base64-encoded back-matter resource.  A
    link dict with rel='diagram' is collected for each successfully rendered
    flow and returned for the caller to attach to the parent group.

    Resource UUIDs are derived deterministically from the FRR key, scope, and
    flow index so that repeated runs produce stable catalogs.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        flows (list, required): The flows array from an FRR info (or cert) block.
        frr_key (str, required): Top-level FRR key (e.g. 'AFC'), used in filenames.
        scope (str, optional): Cert scope qualifier ('20x' or 'rev5') used in
            filenames. Empty string for the top-level info block. Defaults to ''.

    Returns:
        list: OSCAL link dicts (rel='diagram', href='#uuid', text=activity) for
            each flow that was successfully rendered; may be empty.
    """
    if not flows:
        return []

    file_prefix = f"FRR-{frr_key}-{scope}-" if scope else f"FRR-{frr_key}-"
    links: list = []

    for i, flow in enumerate(flows):
        activity    = (flow.get("activity") or f"Flow {i + 1}").strip()
        description = (flow.get("description") or "").strip()

        mermaid_text = _flow_to_mermaid(flow)
        svg = _mermaid_to_svg(mermaid_text)
        if svg is None:
            continue

        resource_uuid = str(uuid.uuid5(_FLOW_UUID_NAMESPACE, f"{frr_key}/{scope}/{i}"))
        b64_value     = base64.b64encode(svg.encode("utf-8")).decode("ascii")
        filename      = f"{file_prefix}flow-{i + 1}.svg"

        catalog.append_resource(
            uuid=resource_uuid,
            title=activity,
            description=description,
        )
        # append_resource does not yet support base64 payloads; inject directly.
        catalog._dict[catalog.model]["back-matter"]["resources"][-1]["base64"] = {
            "filename":   filename,
            "media-type": "image/svg+xml",
            "value":      b64_value,
        }

        links.append({
            "rel":  "diagram",
            "href": f"#{resource_uuid}",
            "text": activity,
        })

    return links


def _build_frr_ruleset(
    catalog: Catalog, frr_key: str, frr_val: dict
) -> None:
    """Create a top-level group for one FRR ruleset and populate its children.

    The purpose overview part is added via catalog.add_part() with its title set
    directly, so it persists in the catalog's internal state.

    The group's label prop is set to info.short_name (the abbreviated ruleset
    code). If status, web_name, or tag values are present in info, each is
    stored as a FedRAMP-namespace prop.  Each entry in info.subsets becomes a
    child group via _build_frr_subset_groups, establishing the container structure
    before data controls are added.

    Flows (info.flows, info.20x.flows, info.rev5.flows) are converted to Mermaid
    diagrams, rendered to SVG via _mermaid_to_svg, and stored as base64-encoded
    back-matter resources.  A link with rel='diagram' for each successfully
    rendered flow is attached to the group.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        frr_key (str, required): Top-level FRR key (e.g. 'AFC').
        frr_val (dict, required): FRR ruleset dict containing 'info' and 'data'.
    """
    group_id = f"FRR-{frr_key}"
    info = frr_val.get("info", {})
    title = info.get("name", frr_key)
    purpose = info.get("purpose", "")
    short_name = info.get("short_name", frr_key)
    status   = info.get("status", "")
    web_name = info.get("web_name", "")
    tag      = info.get("tag", "")

    extra_props: list = []
    if status:
        extra_props.append({"name": "status",   "ns": FRR_NS, "value": status})
    if web_name:
        extra_props.append({"name": "web_name", "ns": FRR_NS, "value": web_name})
    if tag:
        extra_props.append({"name": "tag",      "ns": FRR_NS, "value": tag})

    extra_props.extend(_effective_entry_props(info.get("effective") or {}))
    extra_props.extend(_effective_entry_props(
        (info.get("20x") or {}).get("effective") or {}, scope="twentyx"
    ))
    extra_props.extend(_effective_entry_props(
        (info.get("rev5") or {}).get("effective") or {}, scope="rev5"
    ))

    flow_links: list = []
    flow_links.extend(_add_flow_resources(catalog, info.get("flows") or [], frr_key))
    flow_links.extend(_add_flow_resources(
        catalog, (info.get("20x") or {}).get("flows") or [], frr_key, scope="twentyx"
    ))
    flow_links.extend(_add_flow_resources(
        catalog, (info.get("rev5") or {}).get("flows") or [], frr_key, scope="rev5"
    ))

    group = catalog.create_control_group(
        parent_id="[root]",
        id=group_id,
        title=title,
        label=short_name,
        props=extra_props,
        links=flow_links,
    )
    if group is None:
        return

    _STATS["groups"] += 1
    if purpose:
        catalog.add_part(group_id, "overview", title="Purpose", prose=purpose)

    created_subset_groups = _build_frr_subset_groups(catalog, group_id, info)

    _emit(f"\n{title}")
    data_block = frr_val.get("data", {})
    subsets_meta = info.get("subsets") or {}
    for scope in ("all", "20x", "rev5"):
        for subset_key, subset_val in data_block.get(scope, {}).items():
            subset_info = subsets_meta.get(subset_key) or {}
            applicable_classes = (subset_info.get("applicability") or {}).get("classes") or []
            _build_frr_subset(
                catalog, group_id, frr_key, subset_key, subset_val,
                path=scope, existing_groups=created_subset_groups,
                applicable_classes=applicable_classes,
            )

    # Infer and assign labels for 2nd-level (subset) groups from control IDs.
    subset_rule_ids: dict = {}
    for scope in ("all", "20x", "rev5"):
        for subset_key, subset_val in data_block.get(scope, {}).items():
            rule_ids = [
                rid for rid, v in subset_val.items()
                if rid != "info" and isinstance(v, dict)
            ]
            subset_rule_ids.setdefault(subset_key, []).extend(rule_ids)

    for subset_key, rule_ids in subset_rule_ids.items():
        base_id = f"FRR-{frr_key}-{subset_key}"
        inferred = _infer_group_label(rule_ids)
        if inferred:
            _set_group_label(catalog, base_id, inferred)
        elif rule_ids:
            print(
                f"WARNING: Cannot infer label for group {base_id} — "
                f"control IDs do not share a common prefix: {rule_ids[:5]!r}"
            )


def _build_frr(catalog: Catalog, data: dict) -> None:
    """Populate the catalog with groups and controls from the top-level FRR section.

    Args:
        catalog (Catalog, required): The OSCAL catalog to populate.
        data (dict, required): The full parsed FedRAMP consolidated-rules JSON.
    """
    _emit("\n" + "=" * 72)
    _emit("FRR — FedRAMP Rules")
    _emit("=" * 72)
    for frr_key, frr_val in data.get("FRR", {}).items():
        _build_frr_ruleset(catalog, frr_key, frr_val)


# =============================================================================
# KSI section builders
# =============================================================================

def _build_ksi_indicator(
    catalog: "Catalog", parent_id: str, ind_id: str, ind_data: dict
) -> None:
    """Create an OSCAL control for a single KSI indicator.

    Both simple and varies_by_class indicators produce a SINGLE catalog control
    added to all active 20X profiles.  For varies_by_class indicators, class-
    specific content is recorded in _CLASS_ALTERS for emission as profile alters
    by build_profiles().  All KSI controls carry an ``affects: Providers`` prop.

    If the indicator has a top-level ``force`` value it is included in the
    catalog control props; class-specific force overrides are deferred to alters.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        parent_id (str, required): ID of the parent KSI sub-group.
        ind_id (str, required): Indicator identifier (e.g. 'KSI-CED-RAT').
        ind_data (dict, required): Indicator data dict from the KSI section.
    """
    name = ind_data.get("name", ind_id)
    statement = ind_data.get("statement", "")
    props = _updated_props(ind_data)
    props.append({"name": "affects", "value": "Providers", "ns": FRR_NS})
    top_force = ind_data.get("force")
    if top_force:
        props.append({"name": "force", "value": top_force, "ns": FRR_NS})
    vbc = ind_data.get("varies_by_class")

    ctrl = catalog.create_control(
        parent_id=parent_id,
        id=ind_id,
        title=name,
        label=ind_id,
        statements=[statement] if statement else [],
        props=props,
    )
    if ctrl is None:
        return

    _STATS["controls"] += 1
    _emit_dot()
    _CTRL_AFFECTS[ind_id] = ["Providers"]
    _add_frr_to_profiles(ind_id, "20x")

    if vbc:
        all_20x = _classes_for_path("20x")
        for cls in all_20x:
            class_data = vbc.get(cls, {})
            if not class_data and not statement:
                print(
                    f"WARNING: KSI {ind_id} has no content for class '{cls}' "
                    f"and no top-level statement",
                    file=sys.stderr,
                )
            content = {k: v for k, v in class_data.items() if k not in ("applicable", "rev5_controls_list")}
            if content:
                _CLASS_ALTERS.setdefault(ind_id, {})[cls] = content


def _build_ksi(catalog: Catalog, data: dict) -> None:
    """Populate the catalog with KSI groups and indicator controls.

    Creates a root-level 'KSI' group, then one sub-group per KSI category
    (e.g. 'KSI-CED'), and finally one control per indicator. All KSI indicators
    are registered in the four 20X profiles and none of the Rev5 profiles.

    Args:
        catalog (Catalog, required): The OSCAL catalog being built.
        data (dict, required): The full parsed FedRAMP consolidated-rules JSON.
    """
    ksi = data.get("KSI", {})
    if not ksi:
        return

    _emit("\n" + "=" * 72)
    _emit("KSI — Key Security Indicators")
    _emit("=" * 72)

    root_group = catalog.create_control_group(
        parent_id="[root]",
        id="KSI",
        title="Key Security Indicators",
        label="KSI",
    )
    if root_group is None:
        return
    _STATS["groups"] += 1

    for ksi_key, ksi_val in ksi.items():
        group_id = ksi_val.get("id") or f"KSI-{ksi_key}"
        title = ksi_val.get("name", ksi_key)

        subgroup = catalog.create_control_group(
            parent_id="KSI",
            id=group_id,
            title=title,
            label=group_id,
        )
        if subgroup is None:
            continue
        _STATS["groups"] += 1

        _emit(f"\n{title} ", end="")
        for ind_id, ind_data in ksi_val.get("indicators", {}).items():
            _build_ksi_indicator(catalog, group_id, ind_id, ind_data)
        _emit()


# =============================================================================
# Metadata extraction
# =============================================================================

def load_info(data: dict) -> dict:
    """Validate and extract metadata from the top-level info block.

    Requires ``info.version`` and ``info.meta`` to be present. Derives a
    ``release_label`` from ``info.meta.baseline`` and ``info.version``, and
    exposes the per-path class lists from ``info.meta.profiles``.

    Raises ValueError if any required field is absent or empty.

    Args:
        data (dict, required): The full parsed FedRAMP consolidated-rules JSON.

    Returns:
        dict: Extracted and derived metadata with keys:

            version (str): Raw version string from info.version.

            baseline (str): From info.meta.baseline (e.g. "CR26").

            release_label (str): Derived as meta.baseline + ".v" + version
                (e.g. "CR26.v33").

            profile_classes (dict): Per-path class lists from info.meta.profiles
                (e.g. ``{"20x": ["a", "b", "c"], "rev5": ["b", "c", "d"]}``).

            title (str): From info.title; defaults to "FedRAMP Consolidated Rules".

            description (str): From info.description; defaults to "".

            last_updated (str): From info.last_updated; defaults to "".
    """
    info = data.get("info", {})

    version = info.get("version")
    if not version:
        raise ValueError("info.version is required but absent or empty")

    meta = info.get("meta")
    if meta is None:
        raise ValueError(
            "info.meta is required but absent; ensure the data is schema version 33 or later"
        )

    baseline = meta.get("baseline")
    if not baseline:
        raise ValueError("info.meta.baseline is required but absent or empty")

    profiles = meta.get("profiles")
    if profiles is None:
        raise ValueError("info.meta.profiles is required but absent")

    return {
        "version":         version,
        "baseline":        baseline,
        "release_label":   f"{baseline}.v{version}",
        "profile_classes": profiles,
        "title":           info.get("title", "FedRAMP Consolidated Rules"),
        "description":     info.get("description", ""),
        "last_updated":    info.get("last_updated", ""),
    }


# =============================================================================
# Catalog builder
# =============================================================================

def build_catalog(data: dict, details: dict | None = None) -> Catalog:
    """Create an OSCAL Catalog from the FedRAMP consolidated-rules JSON.

    Resets profile tracking state, then populates the catalog with FRR rules
    (all scopes) and KSI indicators. NIST SP 800-53 Rev 5 control IDs for the
    Rev5 profiles are registered inline during FRR build whenever a class-variant
    rule contains a rev5_controls_list field. Returns the completed catalog.

    The catalog is given a ``metadata.document-ids`` entry (scheme
    DOCUMENT_ID_SCHEME) whose identifier is assigned from CATALOG_FILENAME by
    :func:`assign_document_id`.

    Calls :func:`load_info` to extract and validate ``info.meta``; raises
    ``ValueError`` if the data does not meet schema version 33 requirements.

    Args:
        data (dict, required): The full parsed FedRAMP consolidated-rules JSON.
        details (dict, optional): Provenance dict with ``github_last_modified``
            and ``acquired`` keys as returned by :func:`load_rules`.  When
            provided the values are appended to ``metadata.remarks``.
            Defaults to None.

    Returns:
        Catalog: The populated OSCAL catalog.
    """
    details = details or {}

    global _STATS, _PROFILE_CLASSES
    _STATS = {"groups": 0, "controls": 0}
    _reset_profile_tracking()

    info_meta    = load_info(data)
    _PROFILE_CLASSES = info_meta["profile_classes"]
    title        = info_meta["title"]
    version      = info_meta["release_label"]
    description  = info_meta["description"]
    published    = _date_to_datetime(info_meta["last_updated"])
    now          = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    provenance_lines = []
    if details.get("github_last_modified"):
        provenance_lines.append(
            f"Last published update from the FedRAMP PMO {details['github_last_modified']}"
        )
    if details.get("acquired"):
        provenance_lines.append(f"Acquired {details['acquired']}")
    provenance = "\n".join(provenance_lines)
    remarks = "\n\n".join(filter(None, [description, provenance]))

    catalog = Catalog.new(title=title, version=version)

    catalog.set_metadata({
        "title":         title,
        "version":       version,
        "remarks":       remarks,
        "published":     published,
        "last-modified": now,
    })
    catalog.append_child("metadata/links", {"href": SOURCE_URL, "rel": "canonical"})
    catalog.append_child("metadata/links", {"href": ALTERNATE_URL, "rel": "alternate"})
    _add_document_id(catalog, CATALOG_FILENAME)
    presentation_id = f"fedramp-{info_meta['baseline'].lower()}"
    catalog.append_child("metadata/props", {"name": "presentation-id", "ns": CYBERCRAFT_NAMESPACE, "value": presentation_id})
    _add_catalog_contacts(catalog)

    catalog.append_resource(
        uuid=_NIST_800_53_REV5_RESOURCE_UUID,
        title="NIST SP 800-53 Rev 5",
        rlinks=[
            {"href": NIST_800_53_REV5_URL},
            {"href": NIST_800_53_REV5_DOI_URL},
        ],
    )

    _build_frr(catalog, data)
    _build_ksi(catalog, data)

    return catalog


# =============================================================================
# Profile alter helpers
# =============================================================================

def _apply_class_alters(
    profile: "Profile", ctrl_id: str, class_key: str, class_data: dict
) -> None:
    """Apply class-specific profile alters for a varies_by_class control.

    Emits alter.removes and alter.adds directives on the profile so that a
    profile-resolution tool replaces catalog content with the class-specific
    version.  The class_data dict is the raw varies_by_class entry for this
    class with 'applicable' and 'rev5_controls_list' already stripped.

    Fields handled:
    - statement: replace {ctrl_id}_smt part (including fi/fib children)
    - force: replace or remove the FRR-ns force prop
    - related: replace related links
    - artifacts: replace assessment-method parts
    - following_information / following_information_bullets (without statement):
        replace item children under the existing statement part
    - corrective_actions: replace remediation part
    - examples / schema: replace guidance parts by class attribute
    - effective_date / timeframe_type / timeframe_num /
      timeframe_num_min / timeframe_num_max: replace FRR-ns props
    - pain_timeframes: replace FRR-ns prop (JSON-serialised complex dict)
    - note / notes: add guidance part (additive)

    Args:
        profile (Profile, required): OSCAL profile to mutate.
        ctrl_id (str, required): The control ID in the FedRAMP catalog.
        class_key (str, required): Class letter (e.g. 'a', 'b').
        class_data (dict, required): Raw varies_by_class entry for this class,
            stripped of 'applicable' and 'rev5_controls_list'.
    """
    smt_id = f"{ctrl_id}_smt"
    has_statement = "statement" in class_data

    # statement: remove old part, add new part (with fi/fib children when present)
    if has_statement:
        smt_part: dict = {"id": smt_id, "name": "statement", "prose": class_data.get("statement", "")}
        fi = class_data.get("following_information")
        fib = class_data.get("following_information_bullets")
        if fi is not None or fib is not None:
            children = []
            if fi is not None:
                fi_items = fi if isinstance(fi, list) else [str(fi)]
                children.append({
                    "name": "item",
                    "prose": "\n".join(f"{i}. {item}" for i, item in enumerate(fi_items, 1)),
                })
            if fib is not None:
                fib_items = fib if isinstance(fib, list) else [str(fib)]
                children.append({
                    "name": "item",
                    "prose": "\n".join(f"- {item}" for item in fib_items),
                })
            if children:
                smt_part["parts"] = children
        profile.add_alter_removes(ctrl_id, by_id=smt_id)
        profile.add_alter_adds(ctrl_id, position="starting", parts=[smt_part])

    # force: remove old, add new when non-empty
    if "force" in class_data:
        profile.add_alter_removes(ctrl_id, by_name="force", by_ns=FRR_NS)
        force_val = class_data.get("force")
        if force_val:
            profile.add_alter_adds(
                ctrl_id,
                props=[{"name": "force", "value": force_val, "ns": FRR_NS}],
            )

    # related links: replace set
    if "related" in class_data:
        profile.add_alter_removes(ctrl_id, by_name="related")
        for rid in (class_data.get("related") or []):
            profile.add_alter_adds(
                ctrl_id,
                links=[{"rel": "related", "href": f"#{rid}"}],
            )

    # artifacts: replace assessment-method parts
    if "artifacts" in class_data:
        profile.add_alter_removes(ctrl_id, by_name="assessment-method")
        for scope in ("all", "20x", "rev5"):
            items = (class_data.get("artifacts") or {}).get(scope) or []
            if items:
                profile.add_alter_adds(
                    ctrl_id,
                    parts=[{
                        "name": "assessment-method",
                        "props": [
                            {"name": "method", "value": "EXAMINE"},
                            {"name": "path", "value": scope, "ns": FRR_NS},
                        ],
                        "parts": [{"name": "assessment-objects", "prose": a} for a in items],
                    }],
                )

    # following_information / bullets without statement
    if not has_statement:
        fi = class_data.get("following_information")
        fib = class_data.get("following_information_bullets")
        if fi is not None or fib is not None:
            child_parts = []
            if fi is not None:
                fi_items = fi if isinstance(fi, list) else [str(fi)]
                child_parts.append({
                    "name": "item",
                    "prose": "\n".join(f"{i}. {item}" for i, item in enumerate(fi_items, 1)),
                })
            if fib is not None:
                fib_items = fib if isinstance(fib, list) else [str(fib)]
                child_parts.append({
                    "name": "item",
                    "prose": "\n".join(f"- {item}" for item in fib_items),
                })
            if child_parts:
                profile.add_alter_removes(ctrl_id, by_name="item")
                profile.add_alter_adds(ctrl_id, by_id=smt_id, position="ending", parts=child_parts)

    # corrective_actions: replace remediation part
    if "corrective_actions" in class_data:
        profile.add_alter_removes(ctrl_id, by_name="remediation")
        ca = class_data.get("corrective_actions") or []
        if ca:
            profile.add_alter_adds(
                ctrl_id,
                parts=[{"name": "remediation", "ns": FRR_NS, "prose": "\n\n".join(ca)}],
            )

    # examples / schema: replace by class attribute
    for key in ("examples", "schema"):
        if key in class_data:
            content = class_data.get(key)
            profile.add_alter_removes(ctrl_id, by_class=key)
            if content:
                gp = _guidance_part(key, content)
                profile.add_alter_adds(
                    ctrl_id,
                    parts=[{
                        "name": "guidance",
                        "class": gp["class"],
                        "title": gp["title"],
                        "prose": gp["prose"],
                    }],
                )

    # extension props: replace FRR-ns props by name
    for field in (
        "effective_date", "timeframe_type",
        "timeframe_num", "timeframe_num_min", "timeframe_num_max",
    ):
        if field in class_data and class_data[field] is not None:
            val = class_data[field]
            str_val = json.dumps(val, ensure_ascii=False) if isinstance(val, dict) else str(val)
            profile.add_alter_removes(ctrl_id, by_name=field, by_ns=FRR_NS)
            profile.add_alter_adds(
                ctrl_id,
                props=[{"name": field, "value": str_val, "ns": FRR_NS}],
            )

    # pain_timeframes: replace FRR-ns prop (complex dict → JSON value)
    if "pain_timeframes" in class_data and class_data["pain_timeframes"] is not None:
        profile.add_alter_removes(ctrl_id, by_name="pain_timeframes", by_ns=FRR_NS)
        profile.add_alter_adds(
            ctrl_id,
            props=[{
                "name": "pain_timeframes",
                "value": json.dumps(class_data["pain_timeframes"], ensure_ascii=False),
                "ns": FRR_NS,
            }],
        )

    # note / notes: add guidance part (class-specific notes are additive)
    notes = _notes_text(class_data)
    if notes:
        profile.add_alter_adds(
            ctrl_id,
            parts=[{"name": "guidance", "title": "Notes", "prose": notes}],
        )


# =============================================================================
# Profile builder
# =============================================================================

def assign_document_id(stem: str) -> str:
    """Assign (or look up) the document identifier for a generated document.

    The identifier is a version 5 UUID of *stem* in DOCUMENT_ID_NAMESPACE, so it is
    the same on every run and for every output format of the document.  Each
    assignment is recorded in the module's in-memory registry (see
    :func:`get_document_ids`).

    Args:
        stem (str, required): The document's filename stem without folder or
            extension, e.g. ``"FedRAMP_2026_OSCAL_catalog"`` (see
            :func:`profile_file_stem`).

    Returns:
        str: The document identifier (a UUID string).
    """
    if stem not in _DOCUMENT_IDS:
        _DOCUMENT_IDS[stem] = str(uuid.uuid5(DOCUMENT_ID_NAMESPACE, stem))
    return _DOCUMENT_IDS[stem]


def get_document_ids() -> dict:
    """Return the document identifiers assigned so far in this process.

    Returns:
        dict: Copy of the in-memory registry mapping filename stem (str) to
        document identifier (str).
    """
    return dict(_DOCUMENT_IDS)


def _add_document_id(oscal_obj, stem: str) -> str:
    """Assign a document ID to *stem* and add it to the document's metadata.

    Appends ``{"scheme": DOCUMENT_ID_SCHEME, "identifier": <id>}`` to
    ``metadata.document-ids``.

    Args:
        oscal_obj (Catalog | Profile, required): The OSCAL document to update.
        stem (str, required): The document's filename stem.

    Returns:
        str: The assigned document identifier.
    """
    doc_id = assign_document_id(stem)
    oscal_obj.append_child(
        "metadata/document-ids", {"scheme": DOCUMENT_ID_SCHEME, "identifier": doc_id}
    )
    return doc_id


def _import_identifier_props(stem: str) -> list:
    """Build the props list identifying an imported document by its document ID.

    Args:
        stem (str, required): Filename stem of the imported catalog or profile.

    Returns:
        list: A one-item list holding the ``import-identifier`` prop dict
        (name IMPORT_IDENTIFIER_PROP, ns CYBERCRAFT_NAMESPACE, value = the
        imported document's ID), suitable for a back-matter resource's ``props``.
    """
    return [{
        "name":  IMPORT_IDENTIFIER_PROP,
        "ns":    CYBERCRAFT_NAMESPACE,
        "value": assign_document_id(stem),
    }]


def profile_file_stem(key: str, audience: str | None = None) -> str:
    """Return the filename stem (no folder or extension) for a generated profile.

    Args:
        key (str, required): Profile key, one of PROFILE_NAMES or TAILORING_PROFILE_NAME.
        audience (str, optional): Source-data ``affects`` value (a key of
            AUDIENCE_FOLDERS).  Ignored for the tailoring profile.  Defaults to None.

    Returns:
        str: ``TAILORING_FILENAME`` for the tailoring profile,
        ``"FedRAMP_2026_OSCAL_profile_<key>_<folder>"`` when an audience is given,
        otherwise ``"FedRAMP_2026_OSCAL_profile_<key>"``.

    Raises:
        KeyError: If *audience* is not a key of AUDIENCE_FOLDERS.
    """
    if key == TAILORING_PROFILE_NAME:
        return TAILORING_FILENAME
    if audience:
        return f"FedRAMP_2026_OSCAL_profile_{key}_{AUDIENCE_FOLDERS[audience]}"
    return f"FedRAMP_2026_OSCAL_profile_{key}"


def _profile_title(key: str, audience: str | None = None) -> str:
    """Build the title for a class-based profile.

    With an audience the title is ``"FedRAMP <ROLE> <PATH> Class <CLASS-ID>"``
    (e.g. ``"FedRAMP Provider 20x Class A"``).  Without one the title is
    ``"FedRAMP <PATH> — Class <CLASS-ID>"`` (e.g. ``"FedRAMP 20X — Class A"``),
    with the 20x path written as ``"20X"``.

    Args:
        key (str, required): Class-based profile key such as ``"20X-A"`` or
            ``"Rev5-B"`` (one of PROFILE_NAMES).
        audience (str, optional): Source-data ``affects`` value (a key of
            AUDIENCE_ROLES, e.g. ``"Providers"``).  An audience not found in
            AUDIENCE_ROLES is used verbatim as the role.  Defaults to None.

    Returns:
        str: The profile title.

    Raises:
        KeyError: If the path prefix of *key* is not in _PROFILE_PATH_LABELS.
    """
    path_key, class_id = key.split("-", 1)
    path = _PROFILE_PATH_LABELS[path_key]
    if audience:
        role = AUDIENCE_ROLES.get(audience, audience)
        return f"FedRAMP {role} {path} Class {class_id}"
    legacy_path = "20X" if path_key == "20X" else path
    return f"FedRAMP {legacy_path} — Class {class_id}"


def build_profiles(
    data: dict,
    details: dict | None = None,
    *,
    catalog_href: str = CATALOG_HREF,
    tailoring_href: str = TAILORING_HREF,
    audience: str | None = None,
) -> dict:
    """Create OSCAL profiles from the accumulated profile tracking state.

    Must be called after build_catalog() so that _PROFILE_FRR, _PROFILE_NIST,
    and _CTRL_AFFECTS are populated. Returns a dict mapping profile name →
    Profile instance.

    Profile layout:
    - 20X-A/B/C/D: import the FedRAMP catalog (catalog_href) with the control
      IDs registered for that profile.  Only classes listed in
      info.meta.profiles["20x"] are generated; absent classes are skipped.
    - Rev5-B/C/D: import the FedRAMP catalog AND the NIST SP 800-53 Rev 5
      tailoring profile (tailoring_href).  Only classes listed in
      info.meta.profiles["rev5"] are generated; absent classes are skipped.
    - Rev5-Tailoring: imports the NIST catalog directly; always included
      regardless of audience or class gating.

    When ``audience`` is supplied the control IDs for each class profile are
    restricted to controls whose ``affects`` prop matches that audience string
    (as recorded in _CTRL_AFFECTS).  The Rev5-Tailoring profile is unaffected by
    this filter — it is always returned as-is.

    Document identifiers:
    - Every profile is given a ``metadata.document-ids`` entry (scheme
      DOCUMENT_ID_SCHEME) assigned from its :func:`profile_file_stem`.
    - Each back-matter resource for an import of the FedRAMP catalog or the
      tailoring profile carries an ``import-identifier`` prop (ns
      CYBERCRAFT_NAMESPACE) whose value is the imported document's ID.  The
      NIST SP 800-53 import of the tailoring profile has no such prop, since
      that catalog is not generated here.

    Calls :func:`load_info` to extract and validate ``info.meta``; raises
    ``ValueError`` if the data does not meet schema version 33 requirements.

    Args:
        data (dict, required): The full parsed FedRAMP consolidated-rules JSON,
            used to populate profile metadata (version, published).
        details (dict, optional): Provenance dict with ``github_last_modified``
            and ``acquired`` keys as returned by :func:`load_rules`.  When
            provided the values are written to each profile's ``metadata.remarks``.
            Defaults to None.
        catalog_href (str, optional): Import href written into profile statements
            pointing at the FedRAMP OSCAL catalog.  Defaults to CATALOG_HREF.
        tailoring_href (str, optional): Import href written into Rev5 class-profile
            statements pointing at the Rev5 tailoring profile.  Defaults to
            TAILORING_HREF.
        audience (str, optional): When set, restricts each class profile's FRR
            control selection to controls whose ``affects`` list contains this
            string (e.g. ``"Providers"``, ``"Assessors"``).  Defaults to None
            (all controls included).  Also sets the class-profile titles to
            ``"FedRAMP <ROLE> <PATH> Class <CLASS-ID>"`` (see :func:`_profile_title`).

    Returns:
        dict: Mapping of profile name (str) to Profile instance.  Only profiles
        for classes present in info.meta.profiles are included (plus Rev5-Tailoring).
    """
    details = details or {}

    info_meta       = load_info(data)
    version         = info_meta["release_label"]
    profile_classes = info_meta["profile_classes"]
    presentation_id = f"fedramp-{info_meta['baseline'].lower()}"
    published       = _date_to_datetime(info_meta["last_updated"])
    now             = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    provenance_lines = []
    if details.get("github_last_modified"):
        provenance_lines.append(
            f"Last published update from the FedRAMP PMO {details['github_last_modified']}"
        )
    if details.get("acquired"):
        provenance_lines.append(f"Acquired {details['acquired']}")
    provenance = "\n".join(provenance_lines)

    profiles = {}

    def _make_profile(key: str, title: str) -> Profile:
        p = Profile.new(title=title, version=version)
        meta = {
            "title":         title,
            "version":       version,
            "published":     published,
            "last-modified": now,
        }
        if provenance:
            meta["remarks"] = provenance
        p.set_metadata(meta)
        p.append_child("metadata/links", {"href": SOURCE_URL, "rel": "canonical"})
        p.append_child("metadata/links", {"href": ALTERNATE_URL, "rel": "alternate"})
        _add_document_id(p, profile_file_stem(key, audience))
        p.append_child("metadata/props", {"name": "presentation-id", "ns": CYBERCRAFT_NAMESPACE, "value": presentation_id})
        return p

    def _filtered_frr_ids(key: str) -> list:
        all_ids = _PROFILE_FRR.get(key, set())
        if audience:
            return sorted(cid for cid in all_ids if audience in _CTRL_AFFECTS.get(cid, []))
        return sorted(all_ids)

    def _set_frr_import(p: Profile, key: str) -> None:
        frr_ids = _filtered_frr_ids(key)
        p.add_import(
            catalog_href,
            title="FedRAMP Consolidated Rules OSCAL Catalog",
            props=_import_identifier_props(CATALOG_FILENAME),
        )
        if frr_ids:
            p.set_import_selection(catalog_href, include_controls=[{"with-ids": frr_ids}])
        else:
            p.set_import_selection(catalog_href, include_all={})

    # --- 20X profiles: import FedRAMP catalog only ---
    # Only generate profiles for classes listed in info.meta.profiles["20x"].
    _20x_classes = {c.lower() for c in (profile_classes.get("20x") or [])}
    for key in ("20X-A", "20X-B", "20X-C", "20X-D"):
        if key[-1].lower() not in _20x_classes:
            continue
        p = _make_profile(key, _profile_title(key, audience))
        _set_frr_import(p, key)
        cls = key[-1].lower()
        frr_ids = set(_filtered_frr_ids(key))
        for ctrl_id, class_alters in _CLASS_ALTERS.items():
            if ctrl_id not in frr_ids:
                continue
            class_data = class_alters.get(cls)
            if class_data:
                _apply_class_alters(p, ctrl_id, cls, class_data)
        profiles[key] = p

    # --- Rev5 Tailoring profile ---
    # Always generated. NIST union is restricted to the active Rev5 classes so
    # that the tailoring does not pull in controls for a class with no profile.
    _rev5_active = [
        cls for cls in ("B", "C", "D")
        if cls.lower() in {c.lower() for c in (profile_classes.get("rev5") or [])}
    ]
    nist_union = sorted(set().union(*[
        _PROFILE_NIST.get(f"Rev5-{cls}", set())
        for cls in _rev5_active
    ]))
    tailoring = _make_profile(TAILORING_PROFILE_NAME, "FedRAMP Rev 5 — Tailoring")
    tailoring.add_import(NIST_800_53_REV5_URL, title="NIST SP 800-53 Revision 5")
    if nist_union:
        tailoring.set_import_selection(
            NIST_800_53_REV5_URL,
            include_controls=[{"with-ids": nist_union}],
        )
    else:
        tailoring.set_import_selection(NIST_800_53_REV5_URL, include_all={})
    profiles[TAILORING_PROFILE_NAME] = tailoring

    # --- Rev5 class profiles: import FedRAMP catalog + tailoring profile ---
    # Only generate profiles for classes listed in info.meta.profiles["rev5"].
    # The tailoring profile replaces the direct NIST catalog import so that
    # FedRAMP's set-parameters and guidance alters are included automatically.
    for key in ("Rev5-B", "Rev5-C", "Rev5-D"):
        if key[-1] not in _rev5_active:
            continue
        p = _make_profile(key, _profile_title(key, audience))
        _set_frr_import(p, key)

        nist_ids = sorted(_PROFILE_NIST.get(key, set()))
        p.add_import(
            tailoring_href,
            title="FedRAMP Rev 5 Tailoring Profile",
            props=_import_identifier_props(TAILORING_FILENAME),
        )
        if nist_ids:
            p.set_import_selection(tailoring_href, include_controls=[{"with-ids": nist_ids}])
        else:
            p.set_import_selection(tailoring_href, include_all={})

        cls = key[-1].lower()
        frr_ids = set(_filtered_frr_ids(key))
        for ctrl_id, class_alters in _CLASS_ALTERS.items():
            if ctrl_id not in frr_ids:
                continue
            class_data = class_alters.get(cls)
            if class_data:
                _apply_class_alters(p, ctrl_id, cls, class_data)

        profiles[key] = p

    # --- Apply CTL modify directives ---
    rev5_class = {f"Rev5-{k}": profiles[f"Rev5-{k}"] for k in _rev5_active}
    _apply_ctl_to_profiles(data, tailoring, rev5_class)

    return profiles


# =============================================================================
# Entry point
# =============================================================================

def main() -> None:
    """Parse CLI arguments, build the catalog and profiles, and write output files."""
    global _VERBOSE

    parser = argparse.ArgumentParser(
        description="Convert FedRAMP consolidated rules to an OSCAL catalog and profiles."
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Download a fresh copy of the source JSON even if a local copy exists.",
    )
    parser.add_argument(
        "--silent",
        action="store_true",
        help="Suppress progress and summary output (errors are always shown).",
    )
    args = parser.parse_args()
    _VERBOSE = not args.silent

    result = load_rules(refresh=args.refresh)
    if result is None:
        sys.exit(1)
    data, details = result

    print_metadata(data)

    catalog = build_catalog(data, details)

    _emit("\n" + "=" * 72)
    _emit("Summary")
    _emit(f"  Groups:   {_STATS['groups']}")
    _emit(f"  Controls: {_STATS['controls']}")
    _emit("=" * 72)

    _emit()
    for fmt in OUTPUT_FORMATS:
        # Catalog → data/OSCAL/{fmt}/
        cat_dir  = os.path.join(OSCAL_OUTPUT_DIR, fmt)
        cat_path = os.path.join(cat_dir, f"{CATALOG_FILENAME}.{fmt}")
        os.makedirs(cat_dir, exist_ok=True)
        if catalog.dump(cat_path, format=fmt, pretty_print=True):
            _emit(f"Catalog written to:  {cat_path}")
        else:
            print(f"ERROR: Failed to write catalog to: {cat_path}")

        # Hrefs are relative from the audience subfolder (one level below format dir).
        cat_href  = f"../{CATALOG_FILENAME}.{fmt}"
        tail_href = f"../{TAILORING_FILENAME}.{fmt}"

        # Tailoring profile (audience-agnostic) → data/OSCAL/{fmt}/
        # Build once per format and extract the tailoring entry.
        base_profiles = build_profiles(data, details, catalog_href=cat_href, tailoring_href=tail_href)
        tailoring = base_profiles.get(TAILORING_PROFILE_NAME)
        if tailoring:
            tail_path = os.path.join(cat_dir, f"{TAILORING_FILENAME}.{fmt}")
            if tailoring.dump(tail_path, format=fmt, pretty_print=True):
                _emit(f"Tailoring written to: {tail_path}")
            else:
                print(f"ERROR: Failed to write tailoring profile to: {tail_path}")

        # Audience-specific profiles → data/OSCAL/{fmt}/{audience_folder}/
        for audience, folder in AUDIENCE_FOLDERS.items():
            aud_profiles = build_profiles(
                data, details,
                catalog_href=cat_href,
                tailoring_href=tail_href,
                audience=audience,
            )
            aud_dir = os.path.join(OSCAL_OUTPUT_DIR, fmt, folder)
            wrote_any = False
            for profile_key, profile in aud_profiles.items():
                if profile_key == TAILORING_PROFILE_NAME:
                    continue
                filename = f"{profile_file_stem(profile_key, audience)}.{fmt}"
                path = os.path.join(aud_dir, filename)
                os.makedirs(aud_dir, exist_ok=True)
                if profile.dump(path, format=fmt, pretty_print=True):
                    _emit(f"Profile written to:  {path}")
                    wrote_any = True
                else:
                    print(f"ERROR: Failed to write profile to: {path}")
            if not wrote_any:
                _emit(f"  (no {fmt}/{folder} profiles produced)")

    # Validate CTL parameter IDs against the NIST SP 800-53 catalog.
    _emit()
    param_ids_used = _collect_ctl_param_ids(data)
    nist_param_ids = _load_nist_param_ids(refresh=args.refresh)
    if nist_param_ids:
        missing = sorted(p for p in param_ids_used if p not in nist_param_ids)
        _emit("=" * 72)
        _emit("CTL Parameter ID Validation")
        _emit(f"  Parameters used:      {len(param_ids_used)}")
        _emit(f"  Not found in catalog: {len(missing)}")
        if missing:
            _emit("  Missing IDs:")
            for pid in missing:
                _emit(f"    {pid}")
        else:
            _emit("  All parameter IDs validated successfully.")
        _emit("=" * 72)
    else:
        _emit("WARNING: NIST catalog unavailable — CTL parameter IDs not validated.")

    if UNHANDLED:
        with open(UNHANDLED_OUTPUT, "w", encoding="utf-8") as fh:
            json.dump(UNHANDLED, fh, indent=2)
        _emit(f"Unhandled keys written to: {UNHANDLED_OUTPUT}")


if __name__ == "__main__":
    main()
