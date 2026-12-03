#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""render.py — 纯标准库 PPTX 生成 / PDF 页数核验 / 产物校验。

与参考实现的差异：渲染前先跑 deck.preflight 版面预检，且「有模板则真继承」
是通过 *保留模板 master/layout/theme/media、只替换 slide/notes 零件* 实现的，
而不是新建空白并贴文本框。无模板时生成最小合法 16:9 deck。

PPTX 是一个 zip 容器：内容写进占位符 shape（按 type/idx 绑定模板版式），
文本继承模板的主题字体/字号/项目符号，避免换机字体崩坏。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import deck as DK

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"

CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_NOTES = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
CT_LAYOUT = "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
CT_MASTER = "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
CT_THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
CT_PRES = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"

REL_SLIDE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
REL_NOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
REL_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
REL_MASTER = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster"
REL_THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"


def xml_escape(s: Any) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _ph_attr(ph: Dict[str, Any]) -> str:
    out = f' type="{xml_escape(ph.get("type", ""))}"'
    if ph.get("idx") is not None:
        out += f' idx="{ph["idx"]}"'
    return out


# --------------------------------------------------------------------------- #
# 最小合法模板（无模板时兜底）
# --------------------------------------------------------------------------- #

def _minimal_theme() -> str:
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<a:theme xmlns:a="%s" name="Slides01"><a:themeElements>
<a:clrScheme name="Slides01">
<a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>
<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>
<a:dk2><a:srgbClr val="1F3864"/></a:dk2><a:lt2><a:srgbClr val="EEECE1"/></a:lt2>
<a:accent1><a:srgbClr val="2E5B97"/></a:accent1><a:accent2><a:srgbClr val="B7410E"/></a:accent2>
<a:accent3><a:srgbClr val="6B8E23"/></a:accent3><a:accent4><a:srgbClr val="8B3A62"/></a:accent4>
<a:accent5><a:srgbClr val="3B6F75"/></a:accent5><a:accent6><a:srgbClr val="C55A11"/></a:accent6>
<a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink>
</a:clrScheme>
<a:fontScheme name="Slides01">
<a:majorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont>
<a:minorFont><a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont>
</a:fontScheme>
<a:fmtScheme name="Slides01">
<a:fillStyleLst>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"><a:lumMod val="60000"/><a:lumOff val="40000"/></a:schemeClr></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"><a:lumMod val="80000"/><a:lumOff val="20000"/></a:schemeClr></a:solidFill>
</a:fillStyleLst>
<a:lnStyleLst>
<a:ln w="9525" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/><a:miter lim="800000"/></a:ln>
<a:ln w="25400" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/><a:miter lim="800000"/></a:ln>
<a:ln w="38100" cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:prstDash val="solid"/><a:miter lim="800000"/></a:ln>
</a:lnStyleLst>
<a:effectStyleLst>
<a:effectStyle><a:effectLst/></a:effectStyle>
<a:effectStyle><a:effectLst/></a:effectStyle>
<a:effectStyle><a:effectLst/></a:effectStyle>
</a:effectStyleLst>
<a:bgFillStyleLst>
<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"><a:tint val="95000"/><a:satMod val="170000"/></a:schemeClr></a:solidFill>
<a:solidFill><a:schemeClr val="phClr"><a:tint val="80000"/><a:satMod val="170000"/></a:schemeClr></a:solidFill>
</a:bgFillStyleLst>
</a:fmtScheme>
</a:themeElements><a:objectDefaults/><a:extraClrSchemeLst/></a:theme>
""" % NS_A


def _placeholder_shape(cid: int, name: str, ph_type: str, idx: Optional[str],
                       x: int, y: int, cx: int, cy: int, with_body: bool = True) -> str:
    ph = f'<p:ph type="{ph_type}"'
    if idx is not None:
        ph += f' idx="{idx}"'
    ph += "/>"
    body = (f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:endParaRPr lang="en-US" dirty="0"/>'
            f'</a:p></p:txBody>') if with_body else "<p:txBody/>"
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{cid}" name="{name}"/>'
        f'<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr>{ph}</p:nvPr></p:nvSpPr>'
        f'<p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>{body}</p:sp>'
    )


def _minimal_master() -> str:
    tree = ("<p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/>"
            "<p:nvPr/></p:nvGrpSpPr>"
            "<p:grpSpPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"0\" cy=\"0\"/>"
            "<a:chOff x=\"0\" y=\"0\"/><a:chExt cx=\"0\" cy=\"0\"/></a:xfrm></p:grpSpPr>")
    tree += _placeholder_shape(2, "Title Placeholder 1", "title", None,
                               457200, 274638, 8229600, 1143000)
    tree += _placeholder_shape(3, "Body Placeholder 2", "body", "1",
                               457200, 1600200, 8229600, 4525963)
    tree += "</p:spTree>"
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sldMaster xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
        f'<p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>{tree}</p:cSld>'
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" '
        'accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" '
        'hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/>'
        '<p:sldLayoutId id="2147483650" r:id="rId2"/></p:sldLayoutIdLst>'
        '</p:sldMaster>'
    )


def _minimal_layout_title() -> str:
    tree = ("<p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/>"
            "<p:nvPr/></p:nvGrpSpPr>"
            "<p:grpSpPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"0\" cy=\"0\"/>"
            "<a:chOff x=\"0\" y=\"0\"/><a:chExt cx=\"0\" cy=\"0\"/></a:xfrm></p:grpSpPr>")
    tree += _placeholder_shape(2, "Title 1", "ctrTitle", None,
                               685800, 2130425, 10515600, 1470025)
    tree += _placeholder_shape(3, "Subtitle 2", "subTitle", "1",
                               1371600, 3714750, 9144000, 1143000)
    tree += "</p:spTree>"
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sldLayout xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}" type="title" preserve="1">'
        f'<p:cSld name="Title Slide">{tree}</p:cSld>'
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
    )


def _minimal_layout_content() -> str:
    tree = ("<p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/>"
            "<p:nvPr/></p:nvGrpSpPr>"
            "<p:grpSpPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"0\" cy=\"0\"/>"
            "<a:chOff x=\"0\" y=\"0\"/><a:chExt cx=\"0\" cy=\"0\"/></a:xfrm></p:grpSpPr>")
    tree += _placeholder_shape(2, "Title 1", "title", None,
                               457200, 274638, 8229600, 1143000)
    tree += _placeholder_shape(3, "Content Placeholder 2", "body", "1",
                               457200, 1600200, 8229600, 4525963)
    tree += "</p:spTree>"
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<p:sldLayout xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}" type="obj" preserve="1">'
        f'<p:cSld name="Title and Content">{tree}</p:cSld>'
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
    )


def _core_props() -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<cp:coreProperties '
            'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:title></dc:title><dc:creator></dc:creator><cp:lastModifiedBy></cp:lastModifiedBy>'
            '<dcterms:created xsi:type="dcterms:W3CDTF">2020-01-01T00:00:00Z</dcterms:created>'
            '<dcterms:modified xsi:type="dcterms:W3CDTF">2020-01-01T00:00:00Z</dcterms:modified>'
            '</cp:coreProperties>')


def _app_props(slide_count: int) -> str:
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/'
            'extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/'
            '2006/docPropsVTypes"><Application>Slides01</Application>'
            '<PresentationFormat>Widescreen</PresentationFormat>'
            f'<Slides>{slide_count}</Slides><Notes>{slide_count}</Notes><HiddenSlides>0</HiddenSlides>'
            '<MMClips>0</MMClips><ScaleCrop>false</ScaleCrop><LinksUpToDate>false</LinksUpToDate>'
            '<SharedDoc>false</SharedDoc><HyperlinksChanged>false</HyperlinksChanged>'
            '<AppVersion>1.0</AppVersion></Properties>')


# --------------------------------------------------------------------------- #
# 版式解析（模板 or 最小 deck）
# --------------------------------------------------------------------------- #

def _parse_placeholders(xml_text: str) -> List[Dict[str, Any]]:
    """返回 layout 中的占位符列表：type/idx/name/spPr(原始串)。"""
    out: List[Dict[str, Any]] = []
    # 逐个 <p:sp> 块（layouts 的 spTree 通常为扁平结构，直接子节点即占位符）。
    for block in re.findall(r"<p:sp\b.*?</p:sp>", xml_text, re.S):
        m_ph = re.search(r"<p:ph\b([^>]*)/>", block)
        if not m_ph:
            continue
        attrs = m_ph.group(1)
        m_type = re.search(r'type="([^"]*)"', attrs)
        m_idx = re.search(r'idx="([^"]*)"', attrs)
        if not m_type:
            continue
        m_name = re.search(r'name="([^"]*)"', block)
        m_sppr = re.search(r"<p:spPr\b[^>]*>.*?</p:spPr>", block, re.S)
        sp_pr = m_sppr.group(0) if m_sppr else ""
        out.append({
            "type": m_type.group(1),
            "idx": m_idx.group(1) if m_idx else None,
            "name": m_name.group(1) if m_name else m_type.group(1),
            "spPr": sp_pr,
        })
    return out


# --------------------------------------------------------------------------- #
# 渲染器
# --------------------------------------------------------------------------- #

class DeckRenderer:
    def __init__(self, template_path: Optional[Path] = None):
        self.parts: Dict[str, bytes] = {}
        self.layouts: List[Dict[str, Any]] = []
        self.inherited = template_path is not None
        self.presentation_xml = ""
        self.presentation_rels = ""
        self.content_types = ""
        self.slide_size = (12192000, 6858000)  # 16:9 EMU
        if template_path is not None:
            self._load_template(template_path)
        else:
            self._load_minimal()
        self._classify_layouts()

    # ---- 载入模板：保留 master/layout/theme/media，丢弃旧 slide/notes ---- #
    def _load_template(self, path: Path) -> None:
        try:
            with zipfile.ZipFile(path, "r") as zf:
                for name in zf.namelist():
                    self.parts[name] = zf.read(name)
        except (OSError, zipfile.BadZipFile) as e:
            raise ValueError(f"template not a valid pptx: {e}")
        pres = self.parts.get("ppt/presentation.xml", b"")
        self.presentation_xml = pres.decode("utf-8", errors="replace")
        rels = self.parts.get("ppt/_rels/presentation.xml.rels", b"")
        self.presentation_rels = rels.decode("utf-8", errors="replace")
        self.content_types = self.parts.get("[Content_Types].xml", b"").decode(
            "utf-8", errors="replace")
        m = re.search(r'<p:sldSz[^>]*cx="(\d+)"[^>]*cy="(\d+)"', self.presentation_xml)
        if m:
            self.slide_size = (int(m.group(1)), int(m.group(2)))
        for name in sorted(self.parts):
            if re.fullmatch(r"ppt/slideLayouts/slideLayout\d+\.xml", name):
                txt = self.parts[name].decode("utf-8", errors="replace")
                self.layouts.append({
                    "name": name, "placeholders": _parse_placeholders(txt),
                })

    def _load_minimal(self) -> None:
        self.parts = {
            "[Content_Types].xml": self._minimal_content_types(0).encode("utf-8"),
            "_rels/.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<Relationships xmlns="{NS_REL}">'
                f'<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/'
                f'officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
                f'<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/'
                f'package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                f'<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/'
                f'officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
                f'</Relationships>').encode("utf-8"),
            "docProps/core.xml": _core_props().encode("utf-8"),
            "docProps/app.xml": _app_props(0).encode("utf-8"),
            "ppt/slideMasters/slideMaster1.xml": _minimal_master().encode("utf-8"),
            "ppt/slideMasters/_rels/slideMaster1.xml.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<Relationships xmlns="{NS_REL}">'
                f'<Relationship Id="rId1" Type="{REL_LAYOUT}" Target="../slideLayouts/slideLayout1.xml"/>'
                f'<Relationship Id="rId2" Type="{REL_LAYOUT}" Target="../slideLayouts/slideLayout2.xml"/>'
                f'<Relationship Id="rId3" Type="{REL_THEME}" Target="../theme/theme1.xml"/>'
                f'</Relationships>').encode("utf-8"),
            "ppt/slideLayouts/slideLayout1.xml": _minimal_layout_title().encode("utf-8"),
            "ppt/slideLayouts/slideLayout2.xml": _minimal_layout_content().encode("utf-8"),
            "ppt/slideLayouts/_rels/slideLayout1.xml.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<Relationships xmlns="{NS_REL}">'
                f'<Relationship Id="rId1" Type="{REL_MASTER}" Target="../slideMasters/slideMaster1.xml"/>'
                f'</Relationships>').encode("utf-8"),
            "ppt/slideLayouts/_rels/slideLayout2.xml.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<Relationships xmlns="{NS_REL}">'
                f'<Relationship Id="rId1" Type="{REL_MASTER}" Target="../slideMasters/slideMaster1.xml"/>'
                f'</Relationships>').encode("utf-8"),
            "ppt/theme/theme1.xml": _minimal_theme().encode("utf-8"),
            "ppt/presentation.xml": self._minimal_presentation(0).encode("utf-8"),
            "ppt/_rels/presentation.xml.rels": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<Relationships xmlns="{NS_REL}">'
                f'<Relationship Id="rId1" Type="{REL_MASTER}" Target="slideMasters/slideMaster1.xml"/>'
                f'<Relationship Id="rId2" Type="{REL_THEME}" Target="theme/theme1.xml"/>'
                f'</Relationships>').encode("utf-8"),
            "ppt/presProps.xml": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<p:presentationPr xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}"/>'
                ).encode("utf-8"),
            "ppt/viewProps.xml": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<p:viewPr xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
                '<p:normalViewPr><p:restoredLeft sz="15620"/><p:restoredTop sz="94660"/>'
                '</p:normalViewPr><p:slideViewPr><p:cSldViewPr>'
                '<p:cViewPr varScale="1"><p:scale><a:sx n="100" d="100"/><a:sy n="100" d="100"/>'
                '</p:scale><p:origin x="0" y="0"/></p:cViewPr><p:guideLst/></p:cSldViewPr>'
                '</p:slideViewPr><p:notesTextViewPr><p:cViewPr>'
                '<p:scale><a:sx n="100" d="100"/><a:sy n="100" d="100"/></p:scale>'
                '<p:origin x="0" y="0"/></p:cViewPr></p:notesTextViewPr><p:gridSpacing cx="72008" cy="72008"/>'
                '</p:viewPr>').encode("utf-8"),
            "ppt/tableStyles.xml": (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<a:tblStyleLst xmlns:a="{NS_A}" def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>'
                ).encode("utf-8"),
        }
        self.presentation_xml = self.parts["ppt/presentation.xml"].decode("utf-8")
        self.presentation_rels = self.parts["ppt/_rels/presentation.xml.rels"].decode("utf-8")
        self.content_types = self.parts["[Content_Types].xml"].decode("utf-8")
        self.layouts = [
            {"name": "ppt/slideLayouts/slideLayout1.xml",
             "placeholders": _parse_placeholders(_minimal_layout_title())},
            {"name": "ppt/slideLayouts/slideLayout2.xml",
             "placeholders": _parse_placeholders(_minimal_layout_content())},
        ]

    def _classify_layouts(self) -> None:
        self.title_layout = None
        self.content_layout = None
        for lay in self.layouts:
            types = {ph["type"] for ph in lay["placeholders"]}
            if self.title_layout is None and "ctrTitle" in types:
                self.title_layout = lay
            if self.content_layout is None and "title" in types and (
                    "body" in types or "obj" in types):
                self.content_layout = lay
        if self.content_layout is None and self.layouts:
            self.content_layout = self.layouts[0]
        if self.title_layout is None:
            self.title_layout = self.content_layout

    @staticmethod
    def _minimal_content_types(slide_count: int) -> str:
        ov = []
        for i in range(1, slide_count + 1):
            ov.append(f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="{CT_SLIDE}"/>')
            ov.append(f'<Override PartName="/ppt/notesSlides/notesSlide{i}.xml" ContentType="{CT_NOTES}"/>')
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                f'<Override PartName="/ppt/presentation.xml" ContentType="{CT_PRES}"/>'
                f'<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="{CT_MASTER}"/>'
                f'<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="{CT_LAYOUT}"/>'
                f'<Override PartName="/ppt/slideLayouts/slideLayout2.xml" ContentType="{CT_LAYOUT}"/>'
                f'<Override PartName="/ppt/theme/theme1.xml" ContentType="{CT_THEME}"/>'
                f'<Override PartName="/ppt/presProps.xml" ContentType="application/vnd.openxmlformats-'
                f'officedocument.presentationml.presProps+xml"/>'
                f'<Override PartName="/ppt/viewProps.xml" ContentType="application/vnd.openxmlformats-'
                f'officedocument.presentationml.viewProps+xml"/>'
                f'<Override PartName="/ppt/tableStyles.xml" ContentType="application/vnd.openxmlformats-'
                f'officedocument.presentationml.tableStyles+xml"/>'
                f'<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-'
                f'package.core-properties+xml"/>'
                f'<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-'
                f'officedocument.extended-properties+xml"/>'
                + "".join(ov) + "</Types>")

    @staticmethod
    def _minimal_presentation(slide_count: int) -> str:
        ids = "".join(f'<p:sldId id="{255 + i}" r:id="rId{100 + i}"/>'
                      for i in range(1, slide_count + 1))
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:presentation xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
            '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>'
            f'<p:sldIdLst>{ids}</p:sldIdLst>'
            '<p:sldSz cx="12192000" cy="6858000" type="screen16x9"/>'
            '<p:notesSz cx="6858000" cy="9144000"/></p:presentation>'
        )

    # ---- 布局选择 ---- #
    def _layout_for(self, role: str) -> Dict[str, Any]:
        if role == "title":
            return self.title_layout
        return self.content_layout

    @staticmethod
    def _pick(placeholders: List[Dict[str, Any]], preferred: List[str]) -> Optional[Dict[str, Any]]:
        for pref in preferred:
            for ph in placeholders:
                if ph["type"] == pref:
                    return ph
        return None

    # ---- slide / notes 生成 ---- #
    def _paragraph(self, text: str) -> str:
        return f'<a:p><a:r><a:t>{xml_escape(text)}</a:t></a:r></a:p>'

    def _sp_xml(self, cid: int, ph: Dict[str, Any], paragraphs: List[str]) -> str:
        idx_attr = f' idx="{ph["idx"]}"' if ph.get("idx") is not None else ""
        body = (f'<p:txBody><a:bodyPr/><a:lstStyle/>' +
                "".join(self._paragraph(t) for t in paragraphs) +
                "</p:txBody>")
        sp_pr = ph.get("spPr") or ""
        return (
            f'<p:sp><p:nvSpPr><p:cNvPr id="{cid}" name="{xml_escape(ph.get("name", ""))}"/>'
            f'<p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            f'<p:nvPr><p:ph type="{ph["type"]}"{idx_attr}/></p:nvPr></p:nvSpPr>'
            f'<p:spPr>{sp_pr}</p:spPr>{body}</p:sp>'
        )

    def _slide_xml(self, slide: Dict[str, Any], layout: Dict[str, Any]) -> str:
        phs = layout["placeholders"]
        is_title = slide.get("role") == "title"
        claim = slide.get("claim") or ""
        title = slide.get("title") or claim
        points = [p for p in (slide.get("points") or []) if isinstance(p, str)]
        shapes: List[str] = []
        cid = 2
        if is_title:
            t_ph = self._pick(phs, ["ctrTitle", "title"])
            if t_ph:
                shapes.append(self._sp_xml(cid, t_ph, [title])); cid += 1
            sub_ph = self._pick(phs, ["subTitle", "body", "obj"])
            if sub_ph:
                sub_text = slide.get("subtitle") or (claim if claim != title else "")
                shapes.append(self._sp_xml(cid, sub_ph, [sub_text] if sub_text else [])); cid += 1
        else:
            t_ph = self._pick(phs, ["title", "ctrTitle"])
            if t_ph:
                shapes.append(self._sp_xml(cid, t_ph, [title])); cid += 1
            b_ph = self._pick(phs, ["body", "obj"])
            if b_ph:
                paras = points if points else [claim]
                shapes.append(self._sp_xml(cid, b_ph, paras)); cid += 1
        tree = ("<p:spTree><p:nvGrpSpPr><p:cNvPr id=\"1\" name=\"\"/><p:cNvGrpSpPr/>"
                "<p:nvPr/></p:nvGrpSpPr>"
                "<p:grpSpPr><a:xfrm><a:off x=\"0\" y=\"0\"/><a:ext cx=\"0\" cy=\"0\"/>"
                "<a:chOff x=\"0\" y=\"0\"/><a:chExt cx=\"0\" cy=\"0\"/></a:xfrm></p:grpSpPr>"
                + "".join(shapes) + "</p:spTree>")
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:sld xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
            f'<p:cSld name="Slide">{tree}</p:cSld>'
            '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
        )

    def _notes_xml(self, notes: str) -> str:
        notes = notes or ""
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<p:notes xmlns:a="{NS_A}" xmlns:r="{NS_R}" xmlns:p="{NS_P}">'
            '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/>'
            '<p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>'
            '<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes Placeholder"/><p:cNvSpPr/>'
            '<p:nvPr/></p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/>{self._paragraph(notes)}</p:txBody></p:sp>'
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Slide Image Placeholder"/><p:cNvSpPr/>'
            '<p:nvPr><p:ph type="sldImg"/></p:nvPr></p:nvSpPr><p:spPr/>'
            '<p:txBody><a:bodyPr/><a:lstStyle/></p:txBody></p:sp>'
            '</p:spTree></p:cSld>'
            '<p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
            'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" '
            'accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/></p:clrMapOvr>'
            '</p:notes>'
        )

    # ---- 关系与内容类型更新 ---- #
    @staticmethod
    def _used_rids(rels_text: str) -> set:
        return set(re.findall(r'Id="(rId\d+)"', rels_text))

    def _presentation_rels_after(self, slide_count: int) -> str:
        text = re.sub(r'<Relationship[^>]*Type="[^"]*(?:/slide|/notesSlide)"[^>]*/>', '',
                      self.presentation_rels)
        text = re.sub(r'\s*</Relationships>', '', text, count=1)
        used = self._used_rids(text)
        n = 100
        while f"rId{n}" in used:
            n += 1
        rels = []
        for i in range(1, slide_count + 1):
            rels.append(f'<Relationship Id="rId{n}" Type="{REL_SLIDE}" Target="slides/slide{i}.xml"/>')
            n += 1
        return f'{text}{"".join(rels)}</Relationships>'

    def _content_types_after(self, slide_count: int) -> str:
        text = self.content_types
        text = re.sub(r'<Override[^>]*PartName="/ppt/(?:slides|notesSlides)/[^"]*"[^>]*/>', '', text)
        ov = []
        for i in range(1, slide_count + 1):
            ov.append(f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="{CT_SLIDE}"/>')
            ov.append(f'<Override PartName="/ppt/notesSlides/notesSlide{i}.xml" ContentType="{CT_NOTES}"/>')
        if "</Types>" in text:
            return text.replace("</Types>", "".join(ov) + "</Types>")
        return text + "".join(ov)

    @staticmethod
    def _replace_sldidlst(presentation_xml: str, slide_count: int) -> str:
        ids = "".join(f'<p:sldId id="{255 + i}" r:id="rId{100 + i}"/>'
                      for i in range(1, slide_count + 1))
        new_lst = f"<p:sldIdLst>{ids}</p:sldIdLst>"
        if re.search(r"<p:sldIdLst>.*?</p:sldIdLst>", presentation_xml, re.S):
            return re.sub(r"<p:sldIdLst>.*?</p:sldIdLst>", new_lst,
                          presentation_xml, count=1, flags=re.S)
        if "<p:sldMasterIdLst>" in presentation_xml:
            return re.sub(r"(</p:sldMasterIdLst>)", r"\1" + new_lst,
                          presentation_xml, count=1)
        return presentation_xml.replace("<p:sldSz", new_lst + "<p:sldSz", 1)

    # ---- 主入口 ---- #
    def build(self, deck: Dict[str, Any], out_path: Path) -> Tuple[bool, str, Dict[str, Any]]:
        slides = deck.get("slides") or []
        try:
            slides = sorted(slides, key=lambda s: s.get("index", 0))
        except (TypeError, KeyError):
            pass
        n = len(slides)
        if n == 0:
            return False, "deck 无 slides", {}

        # 丢弃旧 slide/notes 零件。
        for name in list(self.parts):
            if re.match(r"ppt/slides/", name) or re.match(r"ppt/notesSlides/", name):
                del self.parts[name]

        for i, slide in enumerate(slides, start=1):
            layout = self._layout_for(slide.get("role", ""))
            self.parts[f"ppt/slides/slide{i}.xml"] = self._slide_xml(slide, layout).encode("utf-8")
            layout_target = "../slideLayouts/" + layout["name"].rsplit("/", 1)[-1]
            notes = slide.get("speaker_notes") or ""
            rels_slide = (f'<Relationship Id="rId1" Type="{REL_LAYOUT}" Target="{layout_target}"/>')
            if notes.strip():
                rels_slide += f'<Relationship Id="rId2" Type="{REL_NOTES}" Target="../notesSlides/notesSlide{i}.xml"/>'
                self.parts[f"ppt/notesSlides/notesSlide{i}.xml"] = self._notes_xml(notes).encode("utf-8")
                self.parts[f"ppt/notesSlides/_rels/notesSlide{i}.xml.rels"] = (
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    f'<Relationships xmlns="{NS_REL}">'
                    f'<Relationship Id="rId1" Type="{REL_SLIDE}" Target="../slides/slide{i}.xml"/>'
                    f'</Relationships>').encode("utf-8")
            self.parts[f"ppt/slides/_rels/slide{i}.xml.rels"] = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<Relationships xmlns="{NS_REL}">{rels_slide}</Relationships>').encode("utf-8")

        self.parts["ppt/presentation.xml"] = self._replace_sldidlst(
            self.presentation_xml, n).encode("utf-8")
        self.parts["ppt/_rels/presentation.xml.rels"] = self._presentation_rels_after(n).encode("utf-8")
        self.parts["[Content_Types].xml"] = self._content_types_after(n).encode("utf-8")
        self.parts["docProps/app.xml"] = _app_props(n).encode("utf-8")

        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for name, data in self.parts.items():
                    zf.writestr(name, data)
        except OSError as e:
            return False, f"write pptx failed: {e}", {}
        info = {
            "slides": n,
            "inherited_template": self.inherited,
            "slide_size": self.slide_size,
            "notes_slides": sum(1 for s in slides if (s.get("speaker_notes") or "").strip()),
        }
        return True, "", info


# --------------------------------------------------------------------------- #
# 校验 / PDF 页数
# --------------------------------------------------------------------------- #

REQUIRED_PARTS = ("[Content_Types].xml", "ppt/presentation.xml",
                  "ppt/slideMasters/slideMaster1.xml", "ppt/theme/theme1.xml")


def verify_pptx(path: Path) -> Tuple[bool, Optional[str], int]:
    """校验 zip 合法、必要零件齐备，返回 (ok, err, slide_count)。"""
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            bad = zf.testzip()
            if bad is not None:
                return False, f"zip crc error: {bad}", 0
            missing = [r for r in REQUIRED_PARTS if r not in names]
            if missing:
                return False, f"missing parts: {missing}", 0
            pres = zf.read("ppt/presentation.xml").decode("utf-8", errors="replace")
            count = len(re.findall(r"<p:sldId\b", pres))
            return True, None, count
    except (OSError, zipfile.BadZipFile) as e:
        return False, str(e), 0


def pdf_page_count(path: Path) -> int:
    """尽力统计 PDF 页数：优先 /Type /Page 计数，回退 /Count（估算）。"""
    try:
        data = path.read_bytes()
    except OSError:
        return -1
    if not data.startswith(b"%PDF"):
        return -1
    pages = re.findall(rb"/Type\s*/Page\b(?![s])", data)
    if pages:
        return len(pages)
    counts = [int(c) for c in re.findall(rb"/Count\s+(\d+)", data)]
    return counts[-1] if counts else 0


def verify_deck(pptx_path: Path, pdf_path: Optional[Path] = None) -> Dict[str, Any]:
    ok, err, slides = verify_pptx(pptx_path)
    out: Dict[str, Any] = {
        "pptx_ok": ok, "pptx_error": err, "slides": slides,
        "pdf_pages": None, "pdf_match": None,
    }
    if pdf_path is not None:
        out["pdf_pages"] = pdf_page_count(pdf_path)
        out["pdf_match"] = (out["pdf_pages"] == slides)
    return out
