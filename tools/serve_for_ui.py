"""起一个真实的 serve 实例，供浏览器验证侧栏交互。"""

import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
import piexif  # noqa: E402

from photonmap.server import build_server  # noqa: E402

TILES = [
    {
        "name": "测试底图",
        "url": "https://tile.example/{z}/{x}/{y}.png",
        "attribution": "test",
        "maxZoom": 18,
    }
]


def make_photos(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for folder in ("2024春/西湖", "2024夏/青岛"):
        d = root / folder
        d.mkdir(parents=True, exist_ok=True)
        for i in range(3):
            img = Image.new("RGB", (640, 480), (40 + i * 20, 90, 160))
            exif = {
                "0th": {piexif.ImageIFD.Orientation: 6},
                # 给每张照片一个位置，好让它进「已定位」并按文件夹分组
                "GPS": {
                    piexif.GPSIFD.GPSLatitudeRef: "N",
                    piexif.GPSIFD.GPSLatitude: ((30, 1), (15, 1), (0, 1)),
                    piexif.GPSIFD.GPSLongitudeRef: "E",
                    piexif.GPSIFD.GPSLongitude: ((120, 1), (10, 1), (0, 1)),
                },
            }
            img.save(d / f"p{i}.jpg", exif=piexif.dump(exif))

    # 再造几十个文件夹：真实数据里文件夹有两三百个，
    # 侧栏能不能扛住这种量级，光看两个文件夹是看不出来的。
    for n in range(40):
        d = root / f"合集{n:02d}" / f"子目录{n % 5}"
        d.mkdir(parents=True, exist_ok=True)
        for i in range(2):
            img = Image.new("RGB", (320, 240), (60 + n, 120, 90))
            exif = {
                "GPS": {
                    piexif.GPSIFD.GPSLatitudeRef: "N",
                    piexif.GPSIFD.GPSLatitude: ((30, 1), (15, 1), (0, 1)),
                    piexif.GPSIFD.GPSLongitudeRef: "E",
                    piexif.GPSIFD.GPSLongitude: ((120, 1), (10, 1), (0, 1)),
                },
            }
            img.save(d / f"p{i}.jpg", exif=piexif.dump(exif))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="photonmap_ui_"))
    photos = tmp / "photos"
    make_photos(photos)
    server = build_server(photos, TILES, workdir=tmp / "work", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"URL={base}/")
    print(f"WORKDIR={tmp}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
