#!/usr/bin/env python3
# ----------------------------------------------------------------------
# Copyright (c) 2026 LanDen Labs - Dennis Lang
# https://landenlabs.com
# ----------------------------------------------------------------------
# Vendored from EditMotion (py-editor/editmotion) - read-only subset used
# to draw Android VectorDrawable / AnimatedVectorDrawable files.
"""Import / export of Android VectorDrawable and AnimatedVectorDrawable XML."""
from __future__ import annotations

import glob
import math
import os
import re
import xml.etree.ElementTree as ET

from .model import PROP_SPECS, AnimBlock, Document, Keyframe, Layer, coerce, fmt_float, new_id, spec

ANDROID_NS = "http://schemas.android.com/apk/res/android"
AAPT_NS = "http://schemas.android.com/aapt"
A = "{%s}" % ANDROID_NS
AAPT = "{%s}" % AAPT_NS

ET.register_namespace("android", ANDROID_NS)
ET.register_namespace("aapt", AAPT_NS)

VALUE_TYPES = ("floatType", "intType", "colorType", "pathType")


class ImportError_(ValueError):
    pass


def _local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.split("}", 1)[1] if tag.startswith("{") else tag


def _is_comment(el) -> bool:
    return el.tag is ET.Comment


def _parse_xml(text: str) -> ET.Element:
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
    try:
        parser.feed(text)
        return parser.close()
    except ET.ParseError as e:
        raise ImportError_(f"XML error: {e}") from e


_HEADER_RE = re.compile(r"^\s*(?:<\?xml[^>]*\?>\s*)?((?:<!--.*?-->\s*)+)<", re.S)


def _header_comment(text: str) -> str | None:
    m = _HEADER_RE.match(text)
    return m.group(1).strip() if m else None


# --------------------------------------------------------------------------- import

def load(path: str) -> Document:
    with open(path, encoding="utf-8") as f:
        text = f.read()
    doc = loads(text, os.path.dirname(os.path.abspath(path)))
    doc.source_path = path
    return doc


def loads(text: str, base_dir: str | None = None) -> Document:
    root = _parse_xml(text)
    tag = _local(root.tag)
    warnings: list[str] = []
    if tag == "vector":
        doc = Document(_parse_vector(root, warnings))
        doc.source_format = "vector"
    elif tag == "animated-vector":
        doc = _parse_avd(root, base_dir, warnings)
        doc.source_format = "animated-vector"
    else:
        raise ImportError_(f"not a vector drawable: root element is <{tag}>")
    doc.header_comment = _header_comment(text)
    doc.warnings = warnings
    return doc


def _attrs(el, kind: str) -> dict:
    props = {}
    for k, v in el.attrib.items():
        if k.startswith(A):
            name = k[len(A):]
            props[name] = coerce(kind, name, v)
    return props


def _raw_xml(el) -> str:
    el.tail = None
    s = ET.tostring(el, encoding="unicode")
    return re.sub(r'\s+xmlns:(android|aapt)="[^"]*"', "", s)


def _parse_vector(el, warnings) -> Layer:
    root = Layer("vector", _attrs(el, "vector"))
    _parse_children(el, root, warnings)
    return root


def _parse_children(el, parent: Layer, warnings):
    pending = None
    for ch in el:
        if _is_comment(ch):
            pending = ch.text
            continue
        tag = _local(ch.tag)
        if tag in ("group", "path", "clip-path"):
            layer = Layer(tag, _attrs(ch, tag))
            layer.comment = pending
            parent.children.append(layer)
            if tag == "group":
                _parse_children(ch, layer, warnings)
            else:
                for sub in ch:
                    if _is_comment(sub):
                        continue
                    layer.extra_xml.append(_raw_xml(sub))
                    if _local(sub.tag) == "attr":
                        warnings.append(f"'{layer.display_name()}': {sub.get('name')} gradient is kept in the "
                                        f"file but not drawn in the preview")
        else:
            warnings.append(f"unsupported element <{tag}> inside <{_local(el.tag)}> was dropped")
        pending = None


def _resolve(ref: str, base_dir: str | None, kinds: tuple[str, ...]) -> str | None:
    if not ref or not ref.startswith("@") or not base_dir:
        return None
    name = ref.split("/")[-1]
    cands = [os.path.join(base_dir, name + ".xml")]
    res = os.path.dirname(base_dir)
    for k in kinds:
        cands += sorted(glob.glob(os.path.join(res, k + "*", name + ".xml")))
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def _aapt_child(el, attr_name: str):
    for ch in el:
        if _local(ch.tag) == "attr" and ch.get("name") == attr_name:
            for sub in ch:
                if not _is_comment(sub):
                    return sub
    return None


def _parse_avd(root, base_dir, warnings) -> Document:
    vec_el = _aapt_child(root, "android:drawable")
    if vec_el is None:
        ref = root.get(A + "drawable")
        path = _resolve(ref, base_dir, ("drawable",))
        if not path:
            raise ImportError_(f"can't find the drawable {ref!r} referenced by the animated-vector")
        with open(path, encoding="utf-8") as f:
            vec_el = _parse_xml(f.read())
    if _local(vec_el.tag) != "vector":
        raise ImportError_(f"animated-vector drawable must be a <vector>, got <{_local(vec_el.tag)}>")
    doc = Document(_parse_vector(vec_el, warnings))
    groups = iter(new_id, None)  # globally unique objectAnimator ids
    pending = None
    for ch in root:
        if _is_comment(ch):
            pending = ch.text
            continue
        if _local(ch.tag) != "target":
            continue
        target = ch.get(A + "name", "")
        anim = _aapt_child(ch, "android:animation")
        if anim is None:
            ref = ch.get(A + "animation")
            path = _resolve(ref, base_dir, ("animator", "anim"))
            if not path:
                warnings.append(f"target '{target}': animation {ref!r} not found, skipped")
                continue
            with open(path, encoding="utf-8") as f:
                anim = _parse_xml(f.read())
        before = len(doc.blocks)
        _parse_anim(anim, 0, target, doc.blocks, warnings, groups)
        if pending and len(doc.blocks) > before:
            doc.blocks[before].comment = pending
        pending = None
        if doc.find_by_name(target) is None:
            warnings.append(f"target '{target}' doesn't match any layer name")
    return doc


def _int(v, default=0) -> int:
    if v is None:
        return default
    try:
        return int(float(v))
    except ValueError:
        return default


def _repeat_count(v) -> int:
    if v is None:
        return 0
    if v.strip() == "infinite":
        return -1
    return _int(v, 0)


def _repeat_mode(v) -> str:
    if v in ("reverse", "2"):
        return "reverse"
    return "restart"


def _value_type(raw_type, prop: str, *values) -> str:
    if raw_type in VALUE_TYPES:
        return raw_type
    if prop == "pathData":
        return "pathType"
    for v in values:
        if isinstance(v, str) and v.strip().startswith("#"):
            return "colorType"
    if prop in ("fillColor", "strokeColor"):
        return "colorType"
    return "floatType"


def _conv(vt: str, v):
    if v is None:
        return None
    if vt in ("floatType", "intType"):
        try:
            return float(v)
        except ValueError:
            return v
    return v


def _parse_keyframes(pvh_el, prop, vt_raw, warnings):
    raw = []
    for k in pvh_el:
        if _local(k.tag) != "keyframe":
            continue
        fr = k.get(A + "fraction")
        raw.append((None if fr is None else float(fr), k.get(A + "value"), k.get(A + "interpolator"),
                    k.get(A + "valueType")))
    vt = _value_type(vt_raw or next((r[3] for r in raw if r[3]), None), prop, *[r[1] for r in raw])
    return vt, [Keyframe(fr, _conv(vt, v), interp) for fr, v, interp, _ in raw]


def _parse_anim(el, base: float, target: str, out: list, warnings, groups) -> float:
    """Append blocks for one animator element. Returns its end time (ms, may be inf)."""
    tag = _local(el.tag)
    if tag == "set":
        ordering = el.get(A + "ordering", "together")
        t = end = base
        for ch in el:
            if _is_comment(ch) or not isinstance(ch.tag, str):
                continue
            if ordering == "sequentially":
                t = _parse_anim(ch, t, target, out, warnings, groups)
                end = t
                if math.isinf(t):
                    break
            else:
                end = max(end, _parse_anim(ch, base, target, out, warnings, groups))
        return end
    if tag not in ("objectAnimator", "animator"):
        warnings.append(f"target '{target}': unsupported <{tag}> skipped")
        return base
    duration = _int(el.get(A + "duration"), 300)
    start = base + _int(el.get(A + "startOffset"), 0)
    rc = _repeat_count(el.get(A + "repeatCount"))
    rm = _repeat_mode(el.get(A + "repeatMode"))
    interp = el.get(A + "interpolator")
    gid = next(groups)
    common = dict(target=target, start=int(start), duration=duration, interpolator=interp,
                  repeat_count=rc, repeat_mode=rm, group=gid)
    prop = el.get(A + "propertyName")
    if prop:
        vf, vto = el.get(A + "valueFrom"), el.get(A + "valueTo")
        vt = _value_type(el.get(A + "valueType"), prop, vf, vto)
        out.append(AnimBlock(prop=prop, value_type=vt, value_from=_conv(vt, vf), value_to=_conv(vt, vto), **common))
    for ch in el:
        if _local(ch.tag) != "propertyValuesHolder":
            continue
        p = ch.get(A + "propertyName")
        if not p:
            continue
        if any(_local(k.tag) == "keyframe" for k in ch):
            vt, kfs = _parse_keyframes(ch, p, ch.get(A + "valueType"), warnings)
            out.append(AnimBlock(prop=p, value_type=vt, keyframes=kfs, **common))
        else:
            vf, vto = ch.get(A + "valueFrom"), ch.get(A + "valueTo")
            vt = _value_type(ch.get(A + "valueType"), p, vf, vto)
            out.append(AnimBlock(prop=p, value_type=vt, value_from=_conv(vt, vf), value_to=_conv(vt, vto),
                                 **common))
    if el.get(A + "propertyXName") or el.get(A + "pathData"):
        warnings.append(f"target '{target}': motion-path animators (propertyXName/pathData) are not supported")
    return math.inf if rc < 0 else start + duration * (rc + 1)


