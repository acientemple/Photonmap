"""HTTP 层的资源域处理器。

2026-12-04 从 :class:`photonmap.live.LiveHandler` 拆出 —— 那个类当时
45 个方法、1366 行，改动风险最集中。现在按资源域分成五个 mixin：

- :class:`~photonmap.api.photos.PhotosApi` —— 照片列表、文件夹、缩略图、导入
- :class:`~photonmap.api.locate.LocateApi` —— 定位令牌、候选确认、批量定位
- :class:`~photonmap.api.geofiles.GeofilesApi` —— 地理文件登记
- :class:`~photonmap.api.trash.TrashApi` —— 回收站
- :class:`~photonmap.api.geocode.GeocodeApi` —— 地理编码

它们靠 ``self.server`` 拿共享状态，由 ``LiveHandler`` 以 mixin 方式继承。
共用常量（``ENGINES`` / ``MIME_TYPES`` / 瓦片配置）放在
:mod:`photonmap.api.common` —— 留在 ``live.py`` 会让本包反过来 import live，成环。
"""

from __future__ import annotations
