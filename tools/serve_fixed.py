# -*- coding: utf-8 -*-
"""起一个固定端口的 PhotonMap 测试服务，供端到端脚本连。

`serve_for_ui.py` 用随机端口，脚本得去猜哪个端口是它的 —— 本机同时还跑着
别的服务（MusicFree 等），猜错就会连到完全不相干的东西上。这里固定端口，
并把 URL 打到 stdout，脚本直接读。

用法：
    python tools/serve_fixed.py 8799
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from photonmap.live import build_server  # noqa: E402
from tools.serve_for_ui import TILES, make_photos  # noqa: E402


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8799
    tmp = Path(tempfile.mkdtemp(prefix="photonmap_fixed_"))
    photos = tmp / "photos"
    make_photos(photos)
    server = build_server(photos, TILES, workdir=tmp / "work", port=port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"URL=http://127.0.0.1:{port}/", flush=True)
    print(f"WORKDIR={tmp}", flush=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
