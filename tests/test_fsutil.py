import os
import time
from pathlib import Path

from photonmap.fsutil import copy_with_retry


def _make(path: Path, text: str = "x") -> Path:
    path.write_text(text, encoding="utf-8")
    old = time.time() - 86400 * 30  # 30 天前
    os.utime(path, (old, old))
    return path


def test_copy_with_retry_does_not_preserve_mtime_by_default(tmp_path):
    """默认行为必须与今天逐字一致：locate.restore_backup() 依赖它。

    保留旧 mtime 会让 _file_stamp() 算出与索引缓存相同的戳，
    轮询就会误判「文件没变」而跳过重新解析。
    """
    src = _make(tmp_path / "a.jpg")
    dst = tmp_path / "b.jpg"
    copy_with_retry(src, dst)
    assert dst.read_text(encoding="utf-8") == "x"
    assert abs(dst.stat().st_mtime - src.stat().st_mtime) > 3600


def test_copy_with_retry_preserves_mtime_when_asked(tmp_path):
    """回收站还原要用：文件的「修改日期」不该变成被删的那天。"""
    src = _make(tmp_path / "a.jpg")
    dst = tmp_path / "b.jpg"
    copy_with_retry(src, dst, preserve_mtime=True)
    assert dst.read_text(encoding="utf-8") == "x"
    assert dst.stat().st_mtime == src.stat().st_mtime
