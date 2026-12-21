import json
import re
from pathlib import Path

from ifdcr import delta

ROOT = Path(__file__).resolve().parent.parent / "ifdcr"
LOC = {lang: json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
       for lang in ("en", "th", "zh")}


def test_same_keys_in_every_language():
    en = set(LOC["en"])
    for lang in ("th", "zh"):
        assert set(LOC[lang]) == en, f"{lang}: missing {en - set(LOC[lang])}, extra {set(LOC[lang]) - en}"


def test_every_key_used_in_code_exists():
    code = "".join(p.read_text(encoding="utf-8") for p in ROOT.glob("*.py"))
    used = set(re.findall(r'\bt\(\s*"([a-z0-9_.]+)"', code))
    used = {k for k in used if not k.endswith(".")}
    missing = used - set(LOC["en"])
    assert not missing, missing
    diag = (ROOT / "diagnosis.py").read_text(encoding="utf-8")
    finding_keys = set(re.findall(r'Finding\("\w+",\s*[^,]+,\s*"([a-z0-9_]+)"', diag))
    finding_keys |= {"ip_found", "plc_direct_silent", "gateway_silent"}
    assert len(finding_keys) > 30
    for k in finding_keys:
        assert f"f.{k}.title" in LOC["en"], k


def test_every_display_code_has_text():
    for code in delta.DISPLAY_CODES:
        assert f"f.code_{code}.title" in LOC["en"], code


def test_placeholders_match_between_languages():
    ph = re.compile(r"\{(\w+)\}")
    for key, text in LOC["en"].items():
        want = set(ph.findall(text))
        for lang in ("th", "zh"):
            assert set(ph.findall(LOC[lang][key])) == want, (lang, key)


def test_every_problem_says_where_to_fix():
    """Each finding that can be a warning or failure must say WHERE to fix it."""
    diag = (ROOT / "diagnosis.py").read_text(encoding="utf-8")
    keys = set(re.findall(r'Finding\("\w+",\s*(?:FAIL|WARN)[^,]*,\s*"([a-z0-9_]+)"', diag))
    keys |= {"plc_direct_silent", "gateway_silent", "speed_slow_any", "speed_warn_any"}
    keys |= {f"code_{c}" for c, owner in delta.DISPLAY_CODES.items() if owner != "none"}
    assert len(keys) > 25
    missing = [k for k in keys if f"f.{k}.where" not in LOC["en"]]
    assert not missing, missing
