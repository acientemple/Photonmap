# -*- mode: python ; coding: utf-8 -*-
"""命令行入口（打包成 dist\\PhotonMap\\PhotonMapCli.exe，带控制台）。

GUI 的 PhotonMap.exe 是无控制台的（双击就能用），但它跑不了命令行——
launcher 只把第一个参数当目录。所以命令行走这个入口：

    PhotonMapCli.exe yike --album 网盘导入 -o D:\\Photos
    PhotonMapCli.exe scan D:\\Photos
"""

import sys

from photonmap.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
