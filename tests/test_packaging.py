"""Los textos del empaquetado Linux tienen traducción al inglés y los ficheros siguen siendo válidos."""
import configparser
import xml.etree.ElementTree as ET
from pathlib import Path

LINUX = Path(__file__).resolve().parent.parent / "packaging" / "linux"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def test_desktop_has_english_variants():
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    cp.read(LINUX / "io.github.tgshare.desktop", encoding="utf-8")
    entry = cp["Desktop Entry"]
    for key in ("GenericName", "Comment", "Keywords"):
        assert entry.get(key), key
        assert entry.get(f"{key}[en]"), f"falta {key}[en]"
    assert entry["Keywords"].endswith(";")
    assert entry["Keywords[en]"].endswith(";")


def test_metainfo_is_valid_and_translated():
    root = ET.parse(LINUX / "io.github.tgshare.metainfo.xml").getroot()
    for tag in ("summary", "description"):
        langs = [e.get(XML_LANG) for e in root.findall(tag)]
        assert None in langs, f"falta {tag} base"
        assert "en" in langs, f"falta {tag} en inglés"
