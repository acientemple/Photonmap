"""导出 KML / KMZ：Google Earth 双击即开，也能导入 Google Maps 的「我的地图」。"""

from __future__ import annotations

import html

import zipfile
from collections import defaultdict
from pathlib import Path
from xml.etree import ElementTree as ET

from ..models import PhotoRecord
from ..thumbnail import ensure_thumbnails
from .base import BaseExporter

KML_NS = "http://www.opengis.net/kml/2.2"
# gx 是 Google 的 KML 扩展命名空间：gx:Track 才能带时间维度。
# Google Earth / 高德 / 百度都认；不认的软件会忽略这个 Placemark，
# 所以同时保留一条普通 LineString 兜底。
GX_NS = "http://www.google.com/kml/ext/2.2"
ET.register_namespace("", KML_NS)
ET.register_namespace("gx", GX_NS)


def _tag(name: str) -> str:
    return f"{{{KML_NS}}}{name}"


def _gx_tag(name: str) -> str:
    return f"{{{GX_NS}}}{name}"


def _coordinates(lat: float, lon: float, alt: float | None = None) -> str:
    if alt is None:
        return f"{lon:.6f},{lat:.6f},0"
    return f"{lon:.6f},{lat:.6f},{alt:.1f}"


def _description(photo: PhotoRecord, assets_dir: Path) -> str:
    """KML 的 description 是 HTML，缩略图用相对路径引用。

    ElementTree 不支持原生 CDATA，手写 ``<![CDATA[...]]>`` 会被转义成正文，
    所以这里直接给普通 HTML，由 ElementTree 做 XML 转义。
    """
    parts = []
    if photo.thumbnail:
        try:
            rel = Path(photo.thumbnail).relative_to(assets_dir.parent).as_posix()
        except ValueError:
            rel = Path(photo.thumbnail).as_uri()
        parts.append(
            f'<img src="{rel}" alt="{html.escape(photo.name, quote=True)}" style="max-width:320px;max-height:240px;" />'
        )
    meta = []
    if photo.taken_at:
        meta.append(f"拍摄时间：{photo.taken_at:%Y-%m-%d %H:%M:%S}")
    if photo.altitude is not None:
        meta.append(f"海拔：{photo.altitude:.1f} m")
    meta.append(f"坐标：{photo.lat:.6f}, {photo.lon:.6f} (WGS-84)")
    parts.append("<br/>".join(meta))
    return "<br/>".join(parts)


def _ordered_by_time(photos: list[PhotoRecord]) -> list[PhotoRecord]:
    """按拍摄时间排序。

    没有拍摄时间的排在最后（按文件修改时间兜底，至少有个确定顺序）。
    """
    def key(photo: PhotoRecord):
        if photo.taken_at is not None:
            return (0, photo.taken_at.timestamp(), str(photo.path))
        try:
            return (1, photo.path.stat().st_mtime, str(photo.path))
        except OSError:
            return (1, 0.0, str(photo.path))

    return sorted(photos, key=key)


def _iso_time(photo: PhotoRecord) -> str | None:
    """KML 的时间戳：ISO 8601，不带时区（EXIF 的本地时间本身就是裸时间）。"""
    if photo.taken_at is None:
        return None
    return photo.taken_at.isoformat(timespec="seconds")


def _build_route(doc: ET.Element, photos: list[PhotoRecord]) -> None:
    """画拍摄轨迹。

    两条线：
    1. **gx:Track** —— 带时间维度，Google Earth 里能拖时间轴看这一趟怎么走的；
    2. **普通 LineString** —— 兜底，不认 gx 扩展的软件（部分移动端地图）也能显示轨迹。

    gx:Track 要求每个点都有时间戳，所以只收有拍摄时间的照片；
    没有时间的那些仍然出现在上面的点位里，只是不进轨迹。
    """
    ordered = _ordered_by_time(photos)
    if len(ordered) < 2:
        return

    timed = [p for p in ordered if p.taken_at is not None]
    if len(timed) >= 2:
        placemark = ET.SubElement(doc, _tag("Placemark"))
        ET.SubElement(placemark, _tag("name")).text = "拍摄轨迹（带时间）"
        ET.SubElement(placemark, _tag("description")).text = (
            f"按拍摄时间连接的轨迹，共 {len(timed)} 个点。"
            "在 Google Earth 里拖时间轴可以看这一趟是怎么走的。"
        )
        track = ET.SubElement(placemark, _gx_tag("Track"))
        ET.SubElement(track, _tag("altitudeMode")).text = "clampToGround"
        for photo in timed:
            when = ET.SubElement(track, _tag("when"))
            when.text = _iso_time(photo)
        for photo in timed:
            coord = ET.SubElement(track, _gx_tag("coord"))
            alt = photo.altitude if photo.altitude is not None else 0.0
            coord.text = f"{photo.lon:.6f},{photo.lat:.6f},{alt:.1f}"

    # 普通线：不带时间，所有照片都进（没时间的也在里头，至少轨迹是连着的）
    placemark = ET.SubElement(doc, _tag("Placemark"))
    ET.SubElement(placemark, _tag("name")).text = "拍摄轨迹"
    line = ET.SubElement(placemark, _tag("LineString"))
    ET.SubElement(line, _tag("tessellate")).text = "1"
    ET.SubElement(line, _tag("coordinates")).text = " ".join(
        _coordinates(p.lat, p.lon) for p in ordered
    )


class KmlExporter(BaseExporter):
    """生成 .kml 与打包了缩略图的 .kmz。"""

    name = "photos"
    extension = ".kml"

    def __init__(self, group_by_date: bool = True, with_route: bool = True, **options):
        super().__init__(group_by_date=group_by_date, with_route=with_route, **options)
        self.group_by_date = group_by_date
        self.with_route = with_route

    def _build_document(self, photos: list[PhotoRecord], assets_dir: Path) -> ET.Element:
        doc = ET.Element(_tag("Document"))
        ET.SubElement(doc, _tag("name")).text = "照片位置"

        style = ET.SubElement(doc, _tag("Style"), {"id": "photo-style"})
        icon = ET.SubElement(style, _tag("IconStyle"))
        ET.SubElement(icon, _tag("scale")).text = "0.8"

        groups: dict[str, list[PhotoRecord]] = defaultdict(list)
        for photo in photos:
            key = photo.taken_at.strftime("%Y-%m-%d") if photo.taken_at else "未知日期"
            groups[key].append(photo)

        for key in sorted(groups):
            folder = ET.SubElement(doc, _tag("Folder"))
            ET.SubElement(folder, _tag("name")).text = key
            for photo in groups[key]:
                placemark = ET.SubElement(folder, _tag("Placemark"))
                ET.SubElement(placemark, _tag("name")).text = photo.title
                ET.SubElement(placemark, _tag("description")).text = _description(
                    photo, assets_dir
                )
                point = ET.SubElement(placemark, _tag("Point"))
                ET.SubElement(point, _tag("coordinates")).text = _coordinates(
                    photo.lat, photo.lon, photo.altitude
                )

        if self.with_route and len(photos) > 1:
            _build_route(doc, photos)
        return doc

    def export(self, photos: list[PhotoRecord], output_dir: Path) -> Path:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        assets_dir = output_dir / "files"
        prepared = ensure_thumbnails(photos, assets_dir)

        root = ET.Element(_tag("kml"))
        root.append(self._build_document(prepared, assets_dir))
        ET.indent(root, space="  ")
        tree = ET.ElementTree(root)

        kml_path = output_dir / f"{self.name}.kml"
        tree.write(kml_path, encoding="utf-8", xml_declaration=True)

        kmz_path = output_dir / f"{self.name}.kmz"
        with zipfile.ZipFile(kmz_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(kml_path, arcname="doc.kml")
            for thumb in prepared:
                if thumb.thumbnail and Path(thumb.thumbnail).exists():
                    zf.write(thumb.thumbnail, arcname=f"files/{Path(thumb.thumbnail).name}")
        return kmz_path

    def export_kml_only(self, photos: list[PhotoRecord], output_dir: Path) -> Path:
        """只要 .kml（不需要 KMZ）时使用。"""
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        assets_dir = output_dir / "files"
        prepared = ensure_thumbnails(photos, assets_dir)
        root = ET.Element(_tag("kml"))
        root.append(self._build_document(prepared, assets_dir))
        ET.indent(root, space="  ")
        path = output_dir / f"{self.name}.kml"
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
        return path
