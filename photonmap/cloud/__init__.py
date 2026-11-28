"""网络相册接入：把云端的原图拉到本地，再交给本项目的常规流程。

当前只有一刻相册（``photonmap.cloud.yike``）。
"""

from .yike import (  # noqa: F401
    ExifReport,
    SyncReport,
    YikeAlbum,
    YikeClient,
    YikeError,
    YikeFile,
    sync_album,
    verify_exif,
)
