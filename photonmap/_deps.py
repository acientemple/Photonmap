"""运行时取「入口模块」里的协作者（测试的 monkeypatch 点）。

有些协作者被好几个模块用（``write_sidecar``、``make_square_thumbnail``、
``transcode_h264``……），但它们之间的依赖关系会成环：

- ``photonmap.library`` / ``photonmap.live`` / ``photonmap.api.*``
  都要用到它们；
- 而 ``photonmap.server`` 又依赖上面这些模块。

直接 import 会成环，所以约定：**协作者挂在 ``photonmap.server`` 上，
用到的模块在运行时用函数内 import 去取**。测试 monkeypatch
``photonmap.server.<name>`` 就能生效。

2026-12-04 之前这个函数在三个地方各写了一遍（library / live / api.common），
行为一样但维护要改三处。收到这个模块里。
"""

from __future__ import annotations

from typing import Any


def server_dep(name: str) -> Any:
    """取入口模块 ``photonmap.server`` 里的同名协作者。

    例：``server_dep("write_sidecar")`` 拿到的是当前
    ``photonmap.server.write_sidecar``（测试可能已 monkeypatch 过）。
    """
    from . import server

    return getattr(server, name)
