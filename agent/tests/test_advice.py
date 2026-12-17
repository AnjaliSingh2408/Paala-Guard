import json
from pathlib import Path

import pytest

from paalaguard import strings
from paalaguard.advice import FIXED_REPLY_IDS, allowed_advice, get_advice, load_library

ROOT = Path(__file__).resolve().parents[2]
FARMS = {f["farm_id"]: f for f in json.loads((ROOT / "shared" / "seed" / "farms.json").read_text(encoding="utf-8"))}


def ids(items):
    return {i["advice_id"] for i in items}


@pytest.mark.parametrize("stage", ["vegetative", "flowering", "pod"])
def test_sunita_without_irrigation_never_gets_irr_evening(stage):
    sunita = FARMS["F-HIS-002"]
    assert sunita["irrigation"] is False
    assert "IRR_EVENING" not in ids(allowed_advice(sunita, stage))


def test_sunita_with_livestock_gets_livestock_in():
    assert "LIVESTOCK_IN" in ids(allowed_advice(FARMS["F-HIS-002"], "flowering"))


def test_ramesh_gets_irrigation_but_not_livestock():
    got = ids(allowed_advice(FARMS["F-AGR-001"], "vegetative"))
    assert "IRR_EVENING" in got
    assert "LIVESTOCK_IN" not in got


def test_fixed_reply_is_never_frost_advice():
    for farm in FARMS.values():
        assert not ids(allowed_advice(farm, "vegetative")) & FIXED_REPLY_IDS


def test_every_text_key_exists_in_strings():
    all_keys = set(strings.keys())
    for item in load_library():
        assert item["text_key"] in all_keys, item["advice_id"]


def test_every_string_has_a_romanised_copy_with_same_placeholders():
    data = strings.load_strings()
    for key in strings.keys():
        assert key in data["_romanised"], key
        hi, ro = data[key], data["_romanised"][key]
        if isinstance(hi, str):
            assert strings.placeholders(hi) == strings.placeholders(ro), key


def test_format_and_missing_values():
    text = strings.get("warn_intro", name="Ramesh", min_temp=2)
    assert "Ramesh" in text and "2" in text
    with pytest.raises(KeyError):
        strings.get("warn_intro", name="Ramesh")
    with pytest.raises(KeyError):
        strings.get("no_such_key")


def test_library_shape():
    for item in load_library():
        assert set(item) == {"advice_id", "title_en", "text_key", "crops", "requirements", "source_url"}
    assert get_advice("ASK_KVK")["text_key"] == "ask_kvk"
