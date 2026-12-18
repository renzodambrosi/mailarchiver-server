import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))

from mailarchive.vector import dxf_text, kind_of, svg_text  # noqa: E402


def test_svg_text_and_no_external_entities():
    svg = b'''<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]>
    <svg xmlns="http://www.w3.org/2000/svg"><title>Logo</title>
    <text>Fattura <tspan>Rossi</tspan></text><text>&x;</text></svg>'''
    t = svg_text(svg)
    assert "Logo" in t and "Fattura Rossi" in t
    assert "root:" not in t


def test_dxf_text_and_mtext_codes():
    pairs = [("0", "SECTION"), ("2", "ENTITIES"), ("0", "TEXT"), ("1", "Tav. 3"),
             ("0", "MTEXT"), ("3", "{\\fArial|b1;Note:}\\PMuro "), ("1", "%%c30 \\U+00B1 1"),
             ("0", "DIMENSION"), ("1", "<>"), ("0", "LINE"), ("1", "non testo"), ("0", "EOF")]
    data = "".join(f"{c}\n{v}\n" for c, v in pairs).encode()
    assert dxf_text(data) == "Tav. 3\nNote:\nMuro Ø30 ± 1"


def test_kind_of():
    assert kind_of("image/x-eps", "a.eps", b"%!PS-Adobe-3.0 EPSF-3.0") == "ps"
    assert kind_of("application/octet-stream", "x.bin", b"%!PS-Adobe-3.0") == "ps"
    assert kind_of("application/octet-stream", "p.dxf", b"0\nSECTION\n") == "dxf"
    assert kind_of("image/svg+xml", None, b"<svg/>") == "svg"
    assert kind_of("application/postscript", "a.eps", b"%PDF-1.4") is None
    assert kind_of("image/png", "a.png", b"\x89PNG") is None
